"""Static checks on the Airflow DAG file. Airflow itself isn't a dev dependency (it lives in
its own image), so this guards the contract between the DAG and `apc.orchestration`; the
real DAG is exercised with `airflow dags test` inside the Airflow container."""

import ast
from pathlib import Path

import apc.orchestration as orchestration

DAG_FILE = Path(__file__).resolve().parents[1] / "dags" / "apc_pipeline.py"


def _tree() -> ast.Module:
    return ast.parse(DAG_FILE.read_text())


def test_dag_tasks_only_import_existing_orchestration_functions():
    imported = {
        alias.name
        for node in ast.walk(_tree())
        if isinstance(node, ast.ImportFrom) and node.module == "apc.orchestration"
        for alias in node.names
    }
    assert imported == {
        "run_ingest",
        "select_documents",
        "run_parse",
        "run_extract",
        "run_validate",
        "run_dbt",
    }
    for name in imported:
        assert callable(getattr(orchestration, name))


def test_external_python_tasks_are_self_contained():
    # ExternalPythonOperator ships only the function's source: module-level apc imports
    # would fail in the Airflow interpreter, which doesn't have the pipeline installed.
    tree = _tree()
    top_level = [n for n in tree.body if isinstance(n, ast.ImportFrom)]
    assert not any((n.module or "").startswith("apc") for n in top_level)
    externals = [
        fn
        for fn in ast.walk(tree)
        if isinstance(fn, ast.FunctionDef)
        and any("external_python" in ast.unparse(d) for d in fn.decorator_list)
    ]
    assert {fn.name for fn in externals} == {
        "ingest",
        "documents",
        "process",
        "validate",
        "dbt_build",
    }
    for fn in externals:
        assert "expect_airflow=False" in ast.unparse(fn.decorator_list[0])
        names = {n.id for stmt in fn.body for n in ast.walk(stmt) if isinstance(n, ast.Name)}
        assert not names & {"APC_PYTHON", "DEFAULT_ARGS", "get_current_context"}, fn.name
