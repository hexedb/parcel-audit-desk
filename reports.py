"""Create standalone, read-only HTML snapshots and Excel review packs."""

import json
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.formatting.rule import DataBarRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from engine import analyze, summary

ROOT = Path(__file__).parent


def demo():
    return analyze(
        (ROOT / "invoice.csv").read_text(encoding="utf-8"),
        (ROOT / "rates.json").read_text(encoding="utf-8"),
    )


def render(audit, interactive=False):
    data = json.dumps(
        {
            "interactive": interactive,
            "audit": {k: v for k, v in audit.items() if k != "events"},
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).replace("<", r"\u003c")
    template = (ROOT / "desk.html").read_text(encoding="utf-8")
    if template.count("__AUDIT_PAYLOAD__") != 1:
        raise ValueError("Invalid report template")
    return template.replace("__AUDIT_PAYLOAD__", data)


def table(book, name, headers, widths, values, money=()):
    sheet = book.create_sheet(name)
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "B2"
    sheet.sheet_properties.tabColor = "086858"
    sheet.append(headers)
    for row in values:
        sheet.append(row)
    for i, w in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = w
    for row in sheet:
        n = row[0].row
        sheet.row_dimensions[n].height = 29 if n == 1 else 23
        for c in row:
            if isinstance(c.value, str):
                c.data_type = "s"
            if n > 1 and c.column in money:
                c.number_format = '"$"#,##0.00;[Red]("$"#,##0.00);"-"'
            c.alignment = Alignment(
                horizontal="left" if c.data_type == "s" else "right",
                vertical="center",
                indent=1,
            )
            c.fill = PatternFill(
                "solid",
                fgColor="163A3A" if n == 1 else ("EEF6F4" if n % 2 == 0 else "FFFFFF"),
            )
            c.font = Font(
                name="Calibri",
                size=11,
                color="FFFFFF" if n == 1 else "13332F",
                bold=n == 1 or c.column == 1,
            )
    sheet.auto_filter.ref = sheet.dimensions
    return sheet


def workbook(audit):
    book = Workbook()
    book.remove(book.active)
    s = summary(audit)
    rules = audit["rules"]
    sheet = table(
        book,
        "Overview",
        ["Metric", "Amount (USD)", "Scope"],
        [32, 24, 76],
        [
            [
                "Carrier invoice",
                s["billed"] / 100,
                f"{s['lines']} lines  /  {rules['name']}",
            ],
            [
                "Rated total",
                s["expected"] / 100,
                "Second copies of identical shipments are valued at zero",
            ],
            [
                "Potential overbilling",
                s["excess"] / 100,
                f"{s['flagged']} lines with positive variance, including waived items",
            ],
            [
                "Underbilling",
                s["short"] / 100,
                "Absolute value of negative variances, tracked separately",
            ],
            [
                "Selected for claim",
                s["claimed"] / 100,
                "Only lines explicitly marked Claim appear in the Claim sheet",
            ],
            [
                "Net difference",
                (s["billed"] - s["expected"]) / 100,
                "Overbilling less underbilling",
            ],
        ],
        (2,),
    )
    sheet["A10"] = "Audit fingerprint"
    sheet["B10"] = audit["id"]
    headers = [
        "Line",
        "Tracking",
        "Reason",
        "Billed",
        "Rated",
        "Variance",
        "Review",
        "First line",
        "Reviewer note",
    ]
    rows = sorted(audit["rows"], key=lambda r: -r["delta"])
    for name in ("Claim", "All lines"):
        subset = [r for r in rows if name == "All lines" or r["state"] == "Claim"]
        ws = table(
            book,
            name,
            headers,
            [15, 24, 20, 16, 16, 16, 17, 17, 58],
            [
                [
                    r["line_id"],
                    r["tracking"],
                    r["reason"],
                    r["billed"] / 100,
                    r["expected"] / 100,
                    r["delta"] / 100,
                    r["state"],
                    r["original"],
                    r["note"],
                ]
                for r in subset
            ],
            (4, 5, 6),
        )
        if subset:
            ws.conditional_formatting.add(
                f"F2:F{len(subset) + 1}",
                DataBarRule(
                    start_type="num", start_value=0, end_type="max", color="88D8BD"
                ),
            )
    table(
        book,
        "Rating detail",
        [
            "Line",
            "Zone",
            "Grams",
            "Volume cm3",
            "Half kg steps",
            "Remote",
            "Freight billed",
            "Fuel billed",
            "Fee billed",
            "Freight quote",
            "Fuel quote",
            "Fee quote",
            "Duplicate of",
        ],
        [16, 12, 14, 18, 18, 13, 19, 17, 16, 18, 16, 16, 18],
        [
            [
                r["line_id"],
                r["zone"],
                r["grams"],
                r["quote"]["volume"],
                r["quote"]["steps"],
                r["remote"],
                *[
                    obj[k] / 100
                    for obj in [r, r["quote"]]
                    for k in ("transport", "fuel", "surcharge")
                ],
                r["original"],
            ]
            for r in rows
        ],
        range(7, 13),
    )
    table(
        book,
        "Rates",
        ["Zone", "Base", "Per half kg", "Remote fee", "Fuel (bps)", "Divisor cm3/kg"],
        [16, 15, 20, 17, 18, 21],
        [
            [
                zone,
                band["base_cents"] / 100,
                band["step_cents"] / 100,
                rules["remote_cents"] / 100,
                rules["fuel_bps"],
                rules["divisor"],
            ]
            for zone, band in rules["zones"].items()
        ],
        (2, 3, 4),
    )
    table(
        book,
        "Review history",
        ["Line", "Version", "State", "UTC timestamp", "Note"],
        [17, 14, 16, 40, 65],
        [
            [e["line_id"], e["version"], e["state"], e["changed"], e["note"]]
            for e in audit.get("events", [])
        ],
    )
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


if __name__ == "__main__":
    sample = demo()
    (ROOT / "demo.html").write_text(render(sample), encoding="utf-8")
    (ROOT / "sample.xlsx").write_bytes(workbook(sample))
    print(summary(sample))
