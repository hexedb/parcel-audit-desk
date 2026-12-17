# Parcel Audit Desk

**Which delivery charges should a store dispute?** This local Python app checks an invoice against a rate card, explains each difference and gives the reviewer control over the final claim.

[Interactive HTML demo](demo.html) · [Excel review pack](sample.xlsx) · [Invoice CSV](invoice.csv) · [Rate card](rates.json) · [21 automated tests](test_audit.py)

To explore without installing anything, download **demo.html** using GitHub’s **Download raw file** button and open it in a browser. The report works offline. Select **Duplicate**, then **Compare matching lines** to see two charges for the same shipment.

![Sample invoice breakdown and potential overbilling by cause](preview.png)

## What the sample demonstrates

The 320-line synthetic invoice includes repeated tracking IDs, incorrect fuel charges, incorrect transport charges and remote delivery fees. This is an independent, AI-assisted portfolio demo. All prices and shipments are fictional.

| Check | Result |
| --- | ---: |
| Invoiced | $4,892.70 |
| Expected under the sample rate card | $4,684.54 |
| Positive differences across 46 lines | $210.78 |
| Of which 8 duplicate lines | $108.47 |
| Negative differences across 5 lines | $2.62 |
| Net difference | $208.16 |

The reviewer sees overbilling and underbilling separately. Two additional lines have component differences that cancel out. You can inspect them under **Offset**. The report shows potential discrepancies. It makes no assumption that a carrier will issue a refund.

![Side-by-side trace of shipment NX-41144, including the first and duplicate charges](example.png)

## Run the review workspace

Use Python 3.11 in an activated virtual environment. From the project directory run

```sh
python -m pip install -r requirements.txt
python -m unittest -v
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open [the workspace](http://127.0.0.1:8000/) or [the API explorer](http://127.0.0.1:8000/docs).

1. Inspect line **L-0160**. Its original, **L-0081**, already accounts for the shipment. Use **Compare matching lines** to inspect both entries.
2. Enter a review note, then choose **Add to claim**. On a fresh demo the selected total changes from zero to $30.25. **Waive** excludes an item and **Reopen** restores pending status. Save notes by clicking the appropriate decision button.
3. Choose **Export Excel**. The six sheets include totals, selected claims, every line, rate calculations, the tariff and a review log. The unreviewed [sample workbook](sample.xlsx) starts with an empty Claim sheet.
4. Choose **Save snapshot** to generate a self-contained HTML copy. It includes all lines, rates and current notes. Filters only change what is visible. Review exported files before sharing.
5. Import the same CSV and JSON files to reopen the saved decisions. The workspace URL also identifies the audit. Reordering the CSV or changing the tariff starts a different audit.

## Rating contract

Start from [invoice.csv](invoice.csv) and [rates.json](rates.json). The CSV must use the exact sample header and UTF-8 encoding. The browser accepts up to 5,000 lines, 1.6 MB per invoice and 12 KB per rate card.

| Input | Meaning |
| --- | --- |
| `line_id`, `tracking` | Case-sensitive identifiers, up to 40 characters. Each line ID must be unique. |
| `zone`, `remote` | A zone in the rate card and either 0 or 1 for remote delivery. |
| `grams`, `length_cm`, `width_cm`, `height_cm` | Positive integers. Limit 100 kg and 300 cm per dimension. |
| `transport`, `fuel`, `surcharge` | Nonnegative USD amounts with at most two decimal places. |

Each tracking ID represents one complete parcel. Only identical repeats after the first occurrence are treated as duplicate bills. Conflicting rows stop the import for manual correction. Split billing, returns, taxes, rebates, multiple currencies and carrier-specific minimums require different rules.

- Compare physical kilograms with volume in cubic centimeters divided by the tariff divisor. Round the larger weight up to a half kilogram.
- Apply the zone base plus a fee for every half kilogram. Calculate fuel on that amount in basis points, rounding half cents up. Add the remote fee when applicable.
- Keep all money in integer cents. Compare billed and rated components independently. A positive total difference enters the review queue.

## Implementation and boundaries

| Module | Responsibility |
| --- | --- |
| [engine.py](engine.py) | Validate input, rate parcels and fingerprint the normalized audit with SHA-256. |
| [ledger.py](ledger.py) | Store immutable snapshots and append review events to SQLite. A stale line version returns HTTP 409. |
| [app.py](app.py) | FastAPI endpoints for imports, review decisions and downloads. |
| [desk.html](desk.html) | Browser interface with search, filters, pagination, duplicate comparison and a calculation panel. |
| [reports.py](reports.py) | Build offline HTML and Excel reports. |

Run `python make_sample.py` to recreate the synthetic invoice, then `python reports.py` to refresh both sample exports. These commands overwrite the named sample files. The tests use temporary databases and cover tariff boundaries, rounding, input errors, conflicting updates and report contents.

Keep the service on loopback. It is designed for one trusted local operator. There is no user authentication, external carrier connection or automatic dispute submission. The SQLite database defaults to `audits.db` and can be changed with `AUDIT_DB`. Protect it like the source invoice and keep real data out of the repository.
