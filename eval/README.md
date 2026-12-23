# Evaluation

## Gold labels: `gold/facts_gold.csv` (150 rows, filled in by hand)

One row per company × fiscal year × metric, all on the **unconsolidated** basis. The pipeline never writes to this file, and its predictions are never shown before the labels are complete.

### How to fill a row

1. Open the row's `source_url`: that year's own annual report. Use this report even if a later report restates the figure (ADR-0003).
2. Find the **unconsolidated** statement. Reports with subsidiaries contain both kinds; the consolidated pages say "consolidated" in their titles.
3. Fill in:

| Column | What to write | Example |
|---|---|---|
| `value_as_printed` | Exactly as printed, including brackets for negatives | `(1,234,567)` |
| `unit_scale` | The statement's unit header, as one of `1`, `1000`, `1000000` | `1000` for "Rupees in '000" |
| `value_pkr` | The value in rupees: printed value × unit scale, with a minus sign for brackets | `-1234567000` |
| `pdf_page` | The **PDF page number** shown by your PDF viewer (1-based), not the number printed on the page | `142` |
| `labeler_notes` | Anything unusual: restated, absent line, judgment call | `no lease liabilities line` |

### Metric definitions

From [docs/architecture.md](../docs/architecture.md#metric-definitions):
- **revenue**: net sales or revenue from contracts with customers, after sales tax, excise duty, rebates and discounts.
- **profit_after_tax**: profit/(loss) for the year after taxation.
- **total_assets**: total assets on the statement of financial position.
- **cash**: cash and bank balances (excluding short-term investments).
- **total_debt**: the sum of the components in [ADR-0004](../docs/decisions/0004-total-debt-definition.md): long-term financing (non-current) + current portion + short-term borrowings + lease liabilities (both portions). Write the components in `labeler_notes`, e.g. `LTF 100; CP 20; STB 50; lease 3`, and put the page of the statement of financial position in `pdf_page`.

If a value doesn't exist or you can't decide, leave `value_pkr` empty and explain in `labeler_notes`. An honest blank is better than a guess.

## Split: `split.json`

Companies, not individual facts, are split into **dev** (6) and **held-out** (4). It was drawn once with seed `20261223` before any extractor existed (`make_gold_template.py`).
- Tuning and debugging use **dev only**.
- Held-out results are computed once, at the end (`--final`), and reported as they come out.

## Test questions: `questions.jsonl` (50)

Each line has the question, its split, a category (facts, rank, change, change_filter,
narrative, unanswerable) and the **expected behaviour**: the route, the exact QueryPlan for
numeric questions, or the refusal reason. There are no expected *values*: the correct answer to a
numeric question is computed by running its expected plan over the gold labels, so answer
accuracy can only be scored once the gold CSV is filled.

How they were written: three agents with different personas (equity analyst, journalist,
student) wrote 78 candidates from the project spec alone, without access to the router code,
and a curator agent picked a balanced 50 (31 rejected as duplicates or ambiguous). This keeps
the questions from being tailored to the rules they test. Split: a question naming a held-out
company is held-out; questions naming only dev companies are dev; all-company questions were
assigned by a seeded hash. Disclosure: the author saw the curated list (including held-out
text) when saving it; router tuning uses dev questions and code-review findings only.
