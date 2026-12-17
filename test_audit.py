import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

import httpx
from openpyxl import load_workbook

from app import create_app
from engine import COLUMNS, analyze, summary
from reports import demo

RATE = Path(__file__).with_name("rates.json").read_text()
HEADER = ",".join(COLUMNS) + "\n"
ROW = "L1,T1,A,500,10,10,10,0,4.22,0.53,0"
OVER = ROW.replace("4.22", "4.25")
DUP = HEADER + ROW + "\n" + ROW.replace("L1", "L2")


def first(row=ROW):
    return analyze(HEADER + row, RATE)["rows"][0]


class RatingTests(unittest.TestCase):
    def test_exact_half_kg(self):
        row = first()
        self.assertEqual(
            (row["expected"], row["delta"], row["reason"]), (475, 0, "Matched")
        )

    def test_mass_step(self):
        self.assertEqual(first(ROW.replace("500", "501"))["quote"]["steps"], 2)

    def test_dimensional_boundary(self):
        for length, expected in [(25, 1), (26, 2)]:
            row = first(ROW.replace("10,10,10", f"{length},10,10"))
            self.assertEqual(row["quote"]["steps"], expected)

    def test_remote_and_fuel_round_half_up(self):
        row = first(ROW.replace("500", "1000").replace(",0,4.22", ",1,4.22"))
        self.assertEqual((row["quote"]["fuel"], row["quote"]["surcharge"]), (58, 475))
        # 548 cents x 12.5% = 68.5 cents, including the half cent.
        self.assertEqual(first(ROW.replace("500", "2000"))["quote"]["fuel"], 69)

    def test_duplicate_only_excludes_later_copy(self):
        a, b = analyze(DUP, RATE)["rows"]
        self.assertEqual(a["expected"], 475)
        self.assertEqual(
            (b["original"], b["reason"], b["delta"]), ("L1", "Duplicate", 475)
        )

    def test_conflicting_tracking_records(self):
        with self.assertRaisesRegex(ValueError, "conflicting"):
            analyze(DUP.replace("L2,T1,A", "L2,T1,B"), RATE)

    def test_line_id_collision(self):
        with self.assertRaisesRegex(ValueError, "unique"):
            analyze(DUP.replace("L2", "L1"), RATE)

    def test_no_silent_data_loss(self):
        for bad in [
            "",
            HEADER,
            HEADER + ROW + ",extra",
            HEADER + ROW.replace("4.22", "4.211"),
            HEADER + ROW.replace("T1", "=T1"),
            HEADER + ROW.replace("500", "0"),
            HEADER + ROW.replace(",A,", ",E,"),
            HEADER + ROW.replace("4.22", "-1"),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                analyze(bad, RATE)

    def test_strict_rate_card(self):
        for bad in [
            RATE.replace("1250", "true"),
            RATE.replace("5000", "0"),
            RATE.replace('"name":', '"name":"X","name":'),
            RATE.replace("475", "-1"),
            "{}",
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                analyze(HEADER + ROW, bad)

    def test_ordered_fingerprint(self):
        a = analyze(DUP, RATE)
        normalized = analyze(
            "\ufeff" + DUP.replace("\n", "\r\n"),
            json.dumps(json.loads(RATE), sort_keys=True),
        )
        self.assertEqual(a["id"], normalized["id"])
        self.assertNotEqual(a["id"], analyze(DUP, RATE.replace("1250", "1251"))["id"])

    def test_offset_without_a_claim(self):
        r = first(OVER.replace("0.53", "0.50"))
        self.assertEqual((r["reason"], r["state"]), ("Offset", "Excluded"))

    def test_full_fixture_and_conservation(self):
        s = summary(demo())
        self.assertEqual(
            (s["lines"], s["flagged"], s["excess"], s["short"]), (320, 46, 21078, 262)
        )
        self.assertEqual(s["reasons"]["Duplicate"], 8)
        self.assertEqual(s["billed"] - s["expected"], s["excess"] - s["short"])


class DeskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "test.db"
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(self.db)),
            base_url="http://127.0.0.1",
        )
        self.addAsyncCleanup(self.http.aclose)
        self.files = {"invoice": DUP, "rates": RATE}
        result = await self.http.post("/audits", json=self.files)
        self.url = "/audits/" + result.json()["id"]

    async def mark(self, state="Claim", version=0, note="Checked", line="L2"):
        return await self.http.put(
            self.url + "/lines/" + line,
            json={"state": state, "version": version, "note": note},
        )

    async def snapshot(self):
        return (await self.http.get(self.url)).json()

    async def test_persistence_on_reimport(self):
        await self.mark()
        upload = await self.http.post("/audits", json=self.files)
        self.assertTrue(self.url.endswith(upload.json()["id"]))
        self.assertEqual(summary(await self.snapshot())["claimed"], 475)

    async def test_two_reviewers(self):
        self.assertEqual((await self.mark()).status_code, 200)
        self.assertEqual((await self.mark("Waived")).status_code, 409)
        self.assertEqual(len((await self.snapshot())["events"]), 1)

    async def test_invalid_claims(self):
        self.assertEqual((await self.mark(line="L1")).status_code, 422)
        self.assertEqual((await self.mark(line="unknown")).status_code, 404)
        self.assertEqual((await self.mark("Submitted")).status_code, 422)
        self.assertEqual((await self.mark(note="a" * 201)).status_code, 422)

    async def test_reopen_and_waive(self):
        await self.mark()
        await self.mark("Pending", 1)
        await self.mark("Waived", 2)
        data = await self.snapshot()
        self.assertEqual(
            [e["state"] for e in data["events"]], ["Claim", "Pending", "Waived"]
        )
        self.assertEqual(summary(data)["claimed"], 0)

    async def test_bad_import(self):
        resp = await self.http.post("/audits", json={**self.files, "invoice": "bad"})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(len((await self.snapshot())["rows"]), 2)

    async def test_spreadsheet(self):
        before = load_workbook(
            BytesIO((await self.http.get(self.url + "/download/xlsx")).content)
        )
        self.assertEqual(before["Claim"].max_row, 1)
        await self.mark(note="=1+1")
        after = load_workbook(
            BytesIO((await self.http.get(self.url + "/download/xlsx")).content)
        )
        self.assertEqual(len(after.worksheets), 6)
        self.assertEqual(after["Claim"]["A2"].value, "L2")
        self.assertEqual(after["Claim"]["I2"].data_type, "s")
        self.assertEqual(after["Overview"]["B6"].value, 4.75)
        self.assertEqual(after["Review history"]["C2"].value, "Claim")

    async def test_snapshot_is_read_only(self):
        await self.mark(note="old private note")
        await self.mark("Waived", 1, note="</script><b>note</b>")
        html = (await self.http.get(self.url + "/download/html")).text
        self.assertIn('"interactive":false', html)
        self.assertNotIn("old private note", html)
        self.assertNotIn("</script><b>", html)
        self.assertEqual(html.count("</script>"), 1)

    async def test_unknown_audit(self):
        self.assertEqual((await self.http.get("/audits/missing")).status_code, 404)

    async def test_reject_foreign_origin(self):
        resp = await self.http.post(
            "/audits", json=self.files, headers={"origin": "https://example.invalid"}
        )
        self.assertEqual(resp.status_code, 403)
