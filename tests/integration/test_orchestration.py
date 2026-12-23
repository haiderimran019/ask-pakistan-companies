import pytest

from apc.orchestration import run_extract, run_parse, run_validate, select_documents

pytestmark = pytest.mark.integration


@pytest.fixture
def settings(migrated, store):
    return migrated.model_copy(update={"s3_bucket": store.bucket, "llm_provider": "disabled"})


def test_select_documents_by_ticker_year_and_id(conn, kohc_doc, settings):
    assert select_documents(settings=settings) == [kohc_doc]
    assert select_documents(["KOHC"], [2026], settings=settings) == [kohc_doc]
    assert select_documents(["LUCK"], settings=settings) == []
    assert select_documents(document_id=kohc_doc, settings=settings) == [kohc_doc]
    assert select_documents([], [], "", settings=settings) == [kohc_doc]  # empty = all


def test_stage_functions_run_and_rerun(conn, kohc_doc, settings):
    conn.execute("UPDATE ops.source_document SET parsed_object_key = NULL")
    conn.commit()
    first = run_parse(kohc_doc, settings=settings)
    assert first["pages"] >= 1 and run_parse(kohc_doc, settings=settings) == first
    ex = run_extract(kohc_doc, use_llm=False, settings=settings)
    # The factory PDF has no statements: nothing extracted, everything quarantined, no crash.
    assert ex["candidates"] == 0 and "revenue" in ex["missing"]
    v = run_validate(settings=settings)
    assert v["candidates"] == 0
