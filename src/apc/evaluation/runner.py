"""Run the evaluation: score the pipeline's facts against the gold labels and send every test
question through the same QAService the API uses (same router, SQL, LLM and spend ledger).

Rules this module enforces:
- Tuning happens on the dev split. The held-out split is for the final report: it needs
  `--final`, and every held-out run is appended to a committed log, so a second look is
  visible in git history and needs a stated reason.
- Reports contain rates, counts and fact keys only, never a predicted value or answer text,
  so a run can't show predictions to whoever is labelling the gold CSV.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from apc.config import REPO_ROOT, Settings, get_settings
from apc.evaluation.gold import RESULTS_DIR, gold_as_facts, load_gold, load_questions, load_split
from apc.evaluation.metrics import answer_metrics, fact_metrics, score_question
from apc.qa.facts import Fact, fetch_facts
from apc.qa.plan import METRICS, YEARS

HELDOUT_LOG = RESULTS_DIR / "heldout_log.jsonl"
RUNS_DIR = RESULTS_DIR / "runs"  # every run, kept locally (gitignored)
SPLITS = ("dev", "heldout")


class HeldoutGuardError(RuntimeError):
    """Raised when the held-out split is requested without the final-report safeguards."""


def git_state() -> tuple[str, bool]:
    def git(*args: str) -> str:
        return subprocess.run(  # noqa: S603 - fixed arguments, no user input
            ["git", *args],  # noqa: S607 - git from PATH, as in every developer workflow
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()

    try:
        return git("rev-parse", "--short", "HEAD"), bool(git("status", "--porcelain", "src"))
    except (OSError, subprocess.SubprocessError):
        return "unknown", True


def heldout_runs(log: Path = HELDOUT_LOG) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]


def check_heldout(final: bool, again: str | None, log: Path = HELDOUT_LOG) -> str:
    """Return the reason to log for this held-out run, or raise."""
    if not final:
        raise HeldoutGuardError(
            "The held-out split is for the final report only. Tune on --split dev; when the "
            "system is frozen, run --split heldout --final."
        )
    previous = heldout_runs(log)
    if previous and not (again and again.strip()):
        last = previous[-1]
        raise HeldoutGuardError(
            f"The held-out split was already reported {len(previous)} time(s), last at "
            f"{last['run_at']} on {last['git_sha']}. Running it again needs --again "
            "'<reason>'; the reason is logged in eval/results/heldout_log.jsonl."
        )
    return again.strip() if previous else "first final run"


def predicted_facts(service, tickers: list[str]) -> list[Fact]:
    with service.reader() as conn:
        return fetch_facts(conn, tickers, list(METRICS), list(YEARS))


def run_eval(
    split: str,
    *,
    service,
    settings: Settings | None = None,
    final: bool = False,
    again: str | None = None,
    save_baseline: bool = False,
    results_dir: Path = RESULTS_DIR,
    now: datetime | None = None,
) -> dict[str, Any]:
    if split not in SPLITS:
        raise ValueError(f"split must be one of {SPLITS}")
    s = settings or get_settings()
    log = results_dir / HELDOUT_LOG.name
    reason = check_heldout(final, again, log) if split == "heldout" else None
    now = now or datetime.now(UTC)
    sha, dirty = git_state()

    tickers = load_split()[split]
    gold_all = load_gold()
    gold_split = [g for g in gold_all if g.split == split]
    facts = fact_metrics(gold_split, predicted_facts(service, tickers))

    # Expected answers come from running each question's expected plan over the gold labels
    # with the same compute code, so a question is scorable once its facts are labelled.
    gold_facts = gold_as_facts(gold_all)
    outcomes = []
    for q in (q for q in load_questions() if q.split == split):
        answer, latency, cost = service.ask_measured(q.question, client="eval")
        outcomes.append(score_question(q, answer, latency, cost, gold_facts))

    report = {
        "split": split,
        "run_at": now.isoformat(timespec="seconds"),
        "git_sha": sha,
        "uncommitted_src_changes": dirty,
        "llm": {"provider": s.llm_provider, "model": s.llm_model},
        "embedding_model": s.embedding_model,
        "companies": tickers,
        "gold": {"labelled": facts.labelled, "target_facts": len(gold_split)},
        "facts": facts.as_dict(),
        "answers": answer_metrics(outcomes),
    }

    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    runs = results_dir / RUNS_DIR.name
    runs.mkdir(parents=True, exist_ok=True)
    path = runs / f"{split}-{stamp}-{sha}.json"
    _write(path, report)
    report["saved_to"] = (
        str(path.relative_to(REPO_ROOT)) if path.is_relative_to(REPO_ROOT) else str(path)
    )
    if split == "heldout":
        with log.open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "run_at": report["run_at"],
                        "git_sha": sha,
                        "uncommitted_src_changes": dirty,
                        "reason": reason,
                        "report": path.name,
                    }
                )
                + "\n"
            )
    if save_baseline:
        _write(results_dir / f"baseline-{split}.json", report)
    return report


def _write(path: Path, report: dict[str, Any]) -> None:
    path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")


def summary_lines(report: dict[str, Any]) -> list[str]:
    """Plain-text summary for the CLI: rates and counts only."""

    def rate(d: dict[str, Any]) -> str:
        if d["value"] is None:
            return "n/a (nothing scorable yet)"
        return f"{d['value']:.1%} ({d['hits']}/{d['total']})"

    f, a = report["facts"], report["answers"]
    pending = a["answer_unscorable_pending_gold"]
    lines = [
        f"split {report['split']} @ {report['git_sha']}"
        + (" (uncommitted src changes)" if report["uncommitted_src_changes"] else ""),
        f"gold labelled: {report['gold']['labelled']}/{report['gold']['target_facts']} facts",
        f"coverage (validated facts):  {rate(f['coverage'])}",
        f"extraction accuracy:         {rate(f['extraction_accuracy'])}",
        f"citation correctness:        {rate(f['citation_correctness'])}",
        f"questions:                   {a['questions']}",
        f"route accuracy:              {rate(a['route_accuracy'])}",
        f"plan accuracy:               {rate(a['plan_accuracy'])}",
        f"answer accuracy:             {rate(a['answer_accuracy'])}"
        + (f"  [{pending} numeric questions await gold labels]" if pending else ""),
        f"refusal accuracy:            {rate(a['refusal_accuracy'])}",
        f"false refusal rate:          {rate(a['false_refusal_rate'])}",
        f"latency p50 / p95 (ms):      {a['latency_ms']['p50']} / {a['latency_ms']['p95']}",
        f"LLM cost total / per q:      ${a['cost_usd']['total']}"
        f" / ${a['cost_usd']['per_question']}",
        f"saved: {report.get('saved_to')}",
    ]
    return lines
