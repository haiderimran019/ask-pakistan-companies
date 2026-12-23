import gzip
import json

import pytest

from apc.index.narrative import index_document
from apc.parse.service import parsed_key
from tests.page_factory import line, page

pytestmark = pytest.mark.integration

DIM = 768


class FakeEmbedder:
    """Deterministic vectors: chunk i points mostly along axis i, so search order is known."""

    model = "fake-embed"

    def __init__(self):
        self.calls = 0

    def embed_documents(self, texts, document_id=None):
        self.calls += 1
        return [[1.0 if j == i % DIM else 0.0 for j in range(DIM)] for i in range(len(texts))]


def _store_parsed(store, doc):
    prose = [
        line(120 + i * 12, (60, "The board reviewed strategy and risks this year. " * 2))
        for i in range(30)
    ]
    pages = [
        page(1, line(60, (60, "NOTICE OF ANNUAL GENERAL MEETING")), *prose),
        page(2, line(60, (60, "DIRECTORS\u2019 REPORT")), *prose),
        page(3, *prose),
    ]
    payload = {"pages": [p.to_dict() for p in pages]}
    store.put_overwrite(
        parsed_key(doc),
        gzip.compress(json.dumps(payload).encode()),
        content_type="application/json",
    )


def test_index_is_idempotent_and_searchable(conn, store, kohc_doc):
    _store_parsed(store, kohc_doc)
    emb = FakeEmbedder()
    first = index_document(kohc_doc, conn=conn, store=store, embedder=emb)
    again = index_document(kohc_doc, conn=conn, store=store, embedder=emb)
    assert first.chunks == again.chunks > 0 and first.pages == 2
    rows = conn.execute(
        "SELECT page_no, section, embedding_model FROM ops.narrative_chunk WHERE document_id = %s",
        (kohc_doc,),
    ).fetchall()
    assert len(rows) == first.chunks  # re-run replaced, not duplicated
    assert {r["page_no"] for r in rows} == {2, 3}
    assert {r["section"] for r in rows} == {"Directors' report"}
    query = "[" + ",".join("1" if j == 0 else "0" for j in range(DIM)) + "]"
    top = conn.execute(
        "SELECT chunk_index, page_no FROM ops.narrative_chunk "
        "ORDER BY embedding <=> %s::vector LIMIT 1",
        (query,),
    ).fetchone()
    assert (top["chunk_index"], top["page_no"]) == (0, 2)
