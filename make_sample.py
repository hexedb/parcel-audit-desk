"""Rebuild the deterministic synthetic invoice, including injected billing errors."""

import csv
from pathlib import Path
from random import Random

from engine import COLUMNS, quote, rates

ROOT = Path(__file__).parent


def generate():
    rng = Random(139)
    tariff = rates((ROOT / "rates.json").read_text())
    rows = []
    categories = (
        ["transport"] * 15
        + ["fuel"] * 11
        + ["surcharge"] * 8
        + ["mixed"] * 4
        + ["short"] * 5
        + ["offset"] * 2
        + ["ok"] * 267
    )
    rng.shuffle(categories)
    for i, category in enumerate(categories, 1):
        row = {
            "tracking": f"NX-{41000 + i}",
            "zone": rng.choice("AABBBCCD"),
            "grams": rng.randrange(150, 9500, 10),
            "length_cm": rng.randint(12, 55),
            "width_cm": rng.randint(10, 40),
            "height_cm": rng.randint(5, 30),
            "remote": int(rng.random() < 0.13),
        }
        q = quote(row, tariff)
        row.update({k: q[k] for k in COLUMNS[-3:]})
        if category in ("transport", "mixed"):
            row["transport"] += q["step"] * rng.randint(2, 7)
        if category in ("fuel", "mixed"):
            row["fuel"] += rng.choice([35, 55, 80, 120, 165])
        if category == "surcharge":
            row["surcharge"] += tariff.remote_cents
        if category == "short":
            row["transport"] -= q["step"]
        if category == "offset":
            row["transport"] += 20
            row["fuel"] -= 20
        rows.append(row)
    rows += rng.sample(
        [r for r, c in zip(rows, categories, strict=True) if c == "ok"], 8
    )
    rng.shuffle(rows)
    with (ROOT / "invoice.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for i, row in enumerate(rows, 1):
            writer.writerow(
                {
                    **row,
                    "line_id": f"L-{i:04d}",
                    **{k: f"{row[k] / 100:.2f}" for k in COLUMNS[-3:]},
                }
            )


if __name__ == "__main__":
    generate()
