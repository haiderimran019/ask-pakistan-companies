"""Create the blank gold-label CSV (150 rows) and the company split. Run once.

The owner fills in the true values by reading the PDFs. This script never fills values.
The split is drawn with a fixed seed *before* any tuning and committed, so it cannot be
chosen to flatter results later.
"""

from __future__ import annotations

import csv
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apc.manifest import fiscal_period_end, load_companies, load_manifest  # noqa: E402

SEED = 20261223
N_HELDOUT = 4
METRICS = ["revenue", "profit_after_tax", "total_debt", "total_assets", "cash"]
COLUMNS = [
    "ticker",
    "company",
    "fiscal_year",
    "period_end",
    "metric",
    "basis",
    "split",
    "source_url",
    # --- filled in by hand from the PDF ---
    "value_as_printed",
    "unit_scale",
    "value_pkr",
    "pdf_page",
    "labeler_notes",
]


def main() -> None:
    companies = load_companies(ROOT / "data" / "companies.csv")
    manifest = {(r.ticker, r.fiscal_year): r for r in load_manifest(ROOT / "data" / "manifest.csv")}
    tickers = sorted(companies)
    rng = random.Random(SEED)  # noqa: S311 (reproducible split, not security)
    heldout = sorted(rng.sample(tickers, N_HELDOUT))
    split = {"seed": SEED, "dev": [t for t in tickers if t not in heldout], "heldout": heldout}
    (ROOT / "eval" / "split.json").write_text(json.dumps(split, indent=2) + "\n")

    out = ROOT / "eval" / "gold" / "facts_gold.csv"
    if out.exists():
        raise SystemExit(f"{out} exists; refusing to overwrite hand-entered labels")
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        for t in tickers:
            c = companies[t]
            for fy in (2024, 2025, 2026):
                for m in METRICS:
                    w.writerow(
                        {
                            "ticker": t,
                            "company": c.legal_name,
                            "fiscal_year": fy,
                            "period_end": fiscal_period_end(fy, c.fy_end_month).isoformat(),
                            "metric": m,
                            "basis": "unconsolidated",
                            "split": "heldout" if t in heldout else "dev",
                            "source_url": manifest[(t, fy)].source_url,
                        }
                    )
    print(f"wrote {out} and eval/split.json (heldout={heldout})")


if __name__ == "__main__":
    main()
