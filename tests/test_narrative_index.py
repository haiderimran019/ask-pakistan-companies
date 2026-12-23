import httpx
import pytest

from apc.index.narrative import (
    build_chunks,
    chunk_text,
    find_gutter,
    find_narrative_pages,
    page_text,
)
from apc.llm.client import LLMUnavailable, MemoryLedger, SpendCapExceeded
from apc.llm.embeddings import EmbeddingClient
from tests.page_factory import line, page

FILLER = "The company continued to focus on efficiency and cost control during the year. "


def prose(top: float, x: float = 60, n_lines: int = 20, word: str = "word") -> list:
    """n_lines lines of 8 words each, starting at `top`."""
    out = []
    for i in range(n_lines):
        out += line(top + i * 12, (x, " ".join([word] * 8)))
    return out


def two_column_page(no: int, title: str | None = None):
    ls = [line(60, (60, title))] if title else []
    for i in range(25):
        top = 120 + i * 12
        ls.append(line(top, (60, f"left{i} a b c")) + line(top, (330, f"right{i} d e f")))
    return page(no, *ls)


def test_two_columns_are_read_left_then_right():
    p = two_column_page(5)
    assert find_gutter(p.words, p.width) is not None
    text = page_text(p)
    assert text.index("left24") < text.index("right0")
    assert "left0 a b c left1" in text


def test_single_column_has_no_gutter():
    p = page(1, *[line(100 + i * 12, (60, FILLER)) for i in range(20)])
    assert find_gutter(p.words, p.width) is None


def test_running_header_and_footer_are_dropped():
    p = page(3, line(20, (60, "ANNUAL REPORT 2026")), prose(120), line(820, (60, "Page 33")))
    text = page_text(p)
    assert "ANNUAL" not in text and "Page 33" not in text


def test_sections_start_at_titles_and_stop_at_next_heading():
    pages = [
        page(1, line(60, (60, "NOTICE OF ANNUAL GENERAL MEETING")), prose(120)),
        page(2, line(60, (60, "CHAIRMAN\u2019S REVIEW REPORT")), prose(120)),
        page(3, prose(120)),  # continuation, no heading
        page(4, line(60, (60, "DIRECTORS\u2019 REPORT to the shareholders")), prose(120)),
        page(5, line(60, (60, "photo caption")), *[]),  # too few words: skipped, run continues
        page(6, prose(120)),
        page(7, line(60, (60, "CORPORATE SOCIAL RESPONSIBILITY")), prose(120)),
        page(8, prose(120)),
        page(9, line(60, (60, "INDEPENDENT AUDITOR\u2019S REPORT")), prose(120)),
    ]
    got = [(n.page_no, n.section) for n in find_narrative_pages(pages)]
    assert got == [
        (2, "Chairman's review"),
        (3, "Chairman's review"),
        (4, "Directors' report"),
        (6, "Directors' report"),
    ]


def test_chunks_respect_size_sentences_and_overlap():
    text = FILLER * 40
    chunks = chunk_text(text, size=300, overlap=60)
    assert len(chunks) > 5 and all(len(c) <= 300 for c in chunks)
    assert all(c.endswith(".") for c in chunks[:-1])  # split at sentence ends
    assert chunks[1].startswith(chunks[0][-60:].split(" ", 1)[-1][:10])  # overlap carried
    assert chunk_text("") == [] and chunk_text("short.") == ["short."]
    long_run = "x" * 1000
    assert all(len(c) <= 300 for c in chunk_text(long_run, size=300, overlap=60))


def test_build_chunks_never_cross_pages():
    pages = [
        page(2, line(60, (60, "DIRECTORS\u2019 REPORT")), prose(120, n_lines=60)),
        page(3, prose(120, n_lines=60)),
    ]
    chunks = build_chunks(pages)
    assert {c.page_no for c in chunks} == {2, 3}
    assert all(c.section == "Directors' report" for c in chunks)
    assert next(c.chunk_index for c in chunks if c.page_no == 3) == 0


def _embedder(handler, dim=4, cap=1.0, price=0.0, ledger=None):
    return EmbeddingClient(
        base_url="http://emb.test/v1",
        model="m",
        dim=dim,
        ledger=ledger or MemoryLedger(),
        price_per_mtok=price,
        daily_cap_usd=cap,
        doc_prefix="doc: ",
        query_prefix="q: ",
        batch_size=2,
        transport=httpx.MockTransport(handler),
    )


def test_embedder_batches_prefixes_orders_and_records():
    seen = []

    def handler(req):
        body = httpx.Request("POST", req.url, content=req.content).read()
        import json

        inputs = json.loads(body)["input"]
        seen.append(inputs)
        data = [{"index": i, "embedding": [float(i)] * 4} for i in reversed(range(len(inputs)))]
        return httpx.Response(200, json={"data": data, "usage": {"prompt_tokens": 7}})

    ledger = MemoryLedger()
    emb = _embedder(handler, ledger=ledger)
    vecs = emb.embed_documents(["a", "b", "c"])
    assert seen == [["doc: a", "doc: b"], ["doc: c"]]
    assert vecs == [[0.0] * 4, [1.0] * 4, [0.0] * 4]  # sorted by index
    assert emb.embed_query("x") == [0.0] * 4 and seen[-1] == ["q: x"]
    assert [c.status for c in ledger.calls] == ["ok", "ok", "ok"]
    assert [c.purpose for c in ledger.calls] == ["embed", "embed", "embed_query"]


def test_embedder_rejects_wrong_dimension_and_respects_cap():
    def handler(req):
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 2.0]}]})

    ledger = MemoryLedger()
    with pytest.raises(LLMUnavailable):
        _embedder(handler, ledger=ledger).embed_query("x")
    assert ledger.calls[-1].status == "invalid_output"
    with pytest.raises(SpendCapExceeded):
        _embedder(handler, cap=0.0, price=1000.0).embed_query("x" * 100)


def test_full_width_title_and_intro_then_two_columns():
    ls = [
        line(60, (150, "DIRECTORS\u2019 REPORT TO THE SHAREHOLDERS ACROSS THE PAGE")),
        line(100, (60, "Dear shareholders this intro paragraph runs across the whole page width")),
        line(112, (60, "and continues on a second full width line before the columns begin")),
    ]
    for i in range(25):
        top = 140 + i * 12
        ls.append(line(top, (60, f"left{i} a b c")) + line(top, (330, f"right{i} d e f")))
    p = page(24, *ls)
    assert find_gutter(p.words, p.width) is not None
    text = page_text(p)
    assert text.index("DIRECTORS") < text.index("Dear") < text.index("left0")
    assert text.index("left24") < text.index("right0")
    assert "whole page width and continues" in text
