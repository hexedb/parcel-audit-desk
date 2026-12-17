"""Parcel rating and invoice comparison. Money is always in integer USD cents."""

import csv
import hashlib
import io
import json
import re
from collections import Counter
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

COLUMNS = [
    "line_id",
    "tracking",
    "zone",
    "grams",
    "length_cm",
    "width_cm",
    "height_cm",
    "remote",
    "transport",
    "fuel",
    "surcharge",
]
LIMIT = 5000
Cents = Annotated[int, Field(ge=0, le=1_000_000)]
Zone = Annotated[str, Field(pattern=r"^[A-Z0-9]{1,8}$")]


class Band(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    base_cents: Cents
    step_cents: Cents


class Tariff(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9 ._-]{0,47}$")
    divisor: int = Field(ge=1000, le=20000)
    remote_cents: Cents
    fuel_bps: int = Field(ge=0, le=10000)
    zones: dict[Zone, Band] = Field(min_length=1, max_length=50)


def unique_pairs(items):
    result = {}
    for key, val in items:
        if key in result:
            raise ValueError("Duplicate key in rate card")
        result[key] = val
    return result


def rates(text):
    try:
        return Tariff.model_validate(json.loads(text, object_pairs_hook=unique_pairs))
    except (ValidationError, ValueError, RecursionError) as e:
        raise ValueError(
            "Invalid rate card. Check field names, integer rates and zone codes."
        ) from e


def parse(text, tariff):
    stream = csv.reader(
        io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True
    )
    if next(stream, []) != COLUMNS:
        raise ValueError("Expected columns in this order: " + ", ".join(COLUMNS))
    seen = set()
    for i, raw in enumerate(stream, 1):
        err = f"Row {stream.line_num}: "
        if i > LIMIT:
            raise ValueError(f"Limit is {LIMIT} invoice lines")
        if len(raw) != len(COLUMNS):
            raise ValueError(err + "wrong column count")
        row = dict(zip(COLUMNS, (v.strip() for v in raw), strict=True))
        for key in ("line_id", "tracking"):
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", row[key]):
                raise ValueError(err + "invalid " + key)
        if row["line_id"] in seen:
            raise ValueError(err + "line_id must be unique")
        seen.add(row["line_id"])
        if row["zone"] not in tariff.zones:
            raise ValueError(err + "unknown rate zone")
        for key in COLUMNS[3:7]:
            if not re.fullmatch("[0-9]{1,6}", row[key]) or not 1 <= int(row[key]) <= (
                100000 if key == "grams" else 300
            ):
                raise ValueError(err + "invalid " + key)
            row[key] = int(row[key])
        if row["remote"] not in ("0", "1"):
            raise ValueError(err + "remote must be 0 or 1")
        row["remote"] = int(row["remote"])
        for key in COLUMNS[-3:]:
            if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,2})?", row[key]):
                raise ValueError(err + "invalid USD amount in " + key)
            row[key] = int(Decimal(row[key]) * 100)
        yield row
    if not seen:
        raise ValueError("No invoice rows")


def quote(row, tariff):
    band = tariff.zones[row["zone"]]
    volume = row["length_cm"] * row["width_cm"] * row["height_cm"]
    # One step per started 0.5 kg. Round once, without float conversion.
    mass_steps = (row["grams"] + 499) // 500
    volume_steps = (2 * volume + tariff.divisor - 1) // tariff.divisor
    steps = max(mass_steps, volume_steps)
    transport = band.base_cents + band.step_cents * steps
    fuel = (transport * tariff.fuel_bps + 5000) // 10000
    return {
        "volume": volume,
        "steps": steps,
        "base": band.base_cents,
        "step": band.step_cents,
        "transport": transport,
        "fuel": fuel,
        "surcharge": row["remote"] * tariff.remote_cents,
    }


def analyze(text, rate_text):
    tariff = rates(rate_text)
    rows = []
    tracking = {}
    for line in parse(text, tariff):
        key = line["tracking"]
        original = tracking.get(key)
        calc = quote(line, tariff)
        billed = sum(line[k] for k in COLUMNS[-3:])
        expected = sum(calc[k] for k in COLUMNS[-3:])
        if original:
            if any(line[k] != original[k] for k in COLUMNS[2:]):
                raise ValueError(
                    f"{key}: conflicting shipments share a tracking ID. Split or correct the invoice."
                )
            expected = 0
        else:
            tracking[key] = line
        delta = billed - expected
        diffs = [k for k in COLUMNS[-3:] if line[k] != calc[k]]
        if original and billed:
            reason = "Duplicate"
        elif not delta:
            reason = "Matched" if not diffs else "Offset"
        elif delta < 0:
            reason = "Underbilled"
        else:
            reason = diffs[0].title() if len(diffs) == 1 else "Mixed"
        rows.append(
            {
                **line,
                "quote": calc,
                "original": original["line_id"] if original else None,
                "billed": billed,
                "expected": expected,
                "delta": delta,
                "reason": reason,
                "state": "Pending" if delta > 0 else "Excluded",
                "note": "",
                "version": 0,
            }
        )
    body = {"rules": tariff.model_dump(), "rows": rows}
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {"id": digest, **body}


def summary(audit):
    rows = audit["rows"]
    return {
        "lines": len(rows),
        "billed": sum(r["billed"] for r in rows),
        "expected": sum(r["expected"] for r in rows),
        "excess": sum(max(r["delta"], 0) for r in rows),
        "short": sum(max(-r["delta"], 0) for r in rows),
        "flagged": sum(r["delta"] > 0 for r in rows),
        "claimed": sum(r["delta"] for r in rows if r["state"] == "Claim"),
        "reasons": dict(Counter(r["reason"] for r in rows)),
    }
