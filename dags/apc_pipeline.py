"""Ask Pakistan's Companies: ingest -> parse -> extract -> validate -> dbt.

Airflow only orchestrates. The pipeline code lives in its own virtualenv inside the image
(APC_PYTHON, built from the project's uv.lock), so its dependencies never conflict with
Airflow's. Each task runs one function from `apc.orchestration` in that interpreter; every
stage is idempotent, so retries and re-runs are safe.

Run parameters (Trigger DAG w/ config):
- tickers, fiscal_years: limit the run, e.g. a backfill of one company or one year
- document_id: reprocess a single document (skips ingest)
- refresh: re-download to detect files a company has replaced
- use_llm: allow the grounded LLM fallback for metrics rules cannot find
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

from airflow.sdk import Param, dag, get_current_context, task

APC_PYTHON = os.environ.get("APC_PYTHON", "/opt/apc-venv/bin/python")

DEFAULT_ARGS = {
    "retries": 2,
    "retry_delay": timedelta(minutes=2),
    "retry_exponential_backoff": True,
    "execution_timeout": timedelta(minutes=45),
}


@dag(
    dag_id="apc_pipeline",
    description="Annual reports to validated, cited financial facts",
    schedule=None,  # annual reports change rarely: run on demand or for backfills
    start_date=datetime(2026, 1, 1),
    catchup=False,
    max_active_runs=1,  # one run at a time: ingest writes the manifest file
    default_args=DEFAULT_ARGS,
    tags=["apc"],
    params={
        "tickers": Param(
            [],
            type="array",
            items={"type": "string"},
            description="Limit to these tickers (empty = all)",
        ),
        "fiscal_years": Param(
            [],
            type="array",
            items={"type": "integer"},
            description="Limit to these fiscal years (empty = all)",
        ),
        "document_id": Param("", type="string", description="Reprocess one document only"),
        "refresh": Param(False, type="boolean", description="Re-download to detect changes"),
        "use_llm": Param(True, type="boolean", description="Allow grounded LLM fallback"),
    },
)
def apc_pipeline():
    @task
    def config() -> dict:
        """Normalise the run parameters once; downstream tasks get them as arguments."""
        p = get_current_context()["params"]
        return {
            "tickers": [t.strip().upper() for t in p["tickers"] if t.strip()],
            "fiscal_years": [int(y) for y in p["fiscal_years"]],
            "document_id": (p["document_id"] or "").strip() or None,
            "refresh": bool(p["refresh"]),
            "use_llm": bool(p["use_llm"]),
        }

    @task.external_python(python=APC_PYTHON, expect_airflow=False, retries=1)
    def ingest(cfg: dict) -> dict:
        from apc.orchestration import run_ingest

        if cfg["document_id"]:
            return {"skipped": "single-document reprocessing"}
        return run_ingest(cfg["tickers"], cfg["fiscal_years"], refresh=cfg["refresh"])

    @task.external_python(python=APC_PYTHON, expect_airflow=False)
    def documents(cfg: dict, _ingested: dict) -> list[str]:
        from apc.orchestration import select_documents

        docs = select_documents(cfg["tickers"], cfg["fiscal_years"], cfg["document_id"])
        if not docs:
            raise ValueError("no documents match the run parameters")
        return docs

    # Parsing a 200-page report holds ~0.5 GB; two at a time fits the 16 GB laptop budget.
    @task.external_python(python=APC_PYTHON, expect_airflow=False, max_active_tis_per_dag=2)
    def process(document_id: str, cfg: dict) -> dict:
        from apc.orchestration import run_extract, run_parse

        parsed = run_parse(document_id)
        extracted = run_extract(document_id, use_llm=cfg["use_llm"])
        return {"document_id": document_id, "pages": parsed["pages"], **extracted}

    @task.external_python(python=APC_PYTHON, expect_airflow=False)
    def validate(cfg: dict, _processed: list[dict]) -> dict:
        from apc.orchestration import run_validate

        return run_validate(cfg["tickers"])

    @task.external_python(python=APC_PYTHON, expect_airflow=False)
    def dbt_build(_validated: dict) -> dict:
        from apc.orchestration import run_dbt

        return run_dbt("build")

    cfg = config()
    docs = documents(cfg, ingest(cfg))
    processed = process.partial(cfg=cfg).expand(document_id=docs)
    dbt_build(validate(cfg, processed))


apc_pipeline()
