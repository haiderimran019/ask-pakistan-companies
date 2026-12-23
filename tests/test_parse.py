import pytest

from apc.parse.pdf import ParsedPage, TextSource, Word, needs_ocr, parse_pdf, words_to_text
from tests.pdf_factory import make_pdf


def test_words_have_top_left_boxes_in_pdf_points():
    pdf = make_pdf([["Revenue 1,234", "Cost of sales (567)", "Statement of profit or loss"]])
    [page] = parse_pdf(pdf)
    assert (page.width, page.height) == (595, 842)
    revenue = next(w for w in page.words if w.text == "Revenue")
    # make_pdf starts text at y=800 from the bottom => about 42pt from the top.
    assert 25 < revenue.top < 45 and revenue.x0 == pytest.approx(50, abs=1)
    assert revenue.x0 < revenue.x1 and revenue.top < revenue.bottom
    assert page.source == TextSource.NATIVE
    assert page.text.splitlines() == [
        "Revenue 1,234",
        "Cost of sales (567)",
        "Statement of profit or loss",
    ]


def test_blank_page_needs_ocr_and_is_marked_none_without_engine():
    [page] = parse_pdf(make_pdf([[]]))
    assert page.source == TextSource.NONE
    assert "native characters" in page.ocr_reason


def test_ocr_engine_used_only_for_pages_that_need_it():
    calls = []

    def fake_ocr(data, index, w, h):
        calls.append(index)
        return [Word("Scanned", 10, 10, 50, 20, conf=91.0)], 91.0

    text_page = ["Statement of Financial Position as at June 30, 2026 with plenty of text"]
    pages = parse_pdf(make_pdf([text_page, []]), ocr=fake_ocr)
    assert calls == [1]  # only the blank second page (0-based index 1)
    assert [p.source for p in pages] == [TextSource.NATIVE, TextSource.OCR]
    assert pages[1].ocr_confidence == 91.0


def test_ocr_failure_is_recorded_not_raised():
    def broken(*a):
        raise RuntimeError("tesseract crashed")

    [page] = parse_pdf(make_pdf([[]]), ocr=broken)
    assert page.source == TextSource.NONE
    assert "OCR failed" in page.ocr_reason


def test_page_filter_parses_only_requested_pages():
    pages = parse_pdf(
        make_pdf([["page one " * 10], ["page two " * 10], ["page three " * 10]]), pages={2}
    )
    assert [p.page_no for p in pages] == [2]


def test_garbled_text_layer_needs_ocr():
    words = [Word("(cid:12)(cid:7)(cid:44)", 0, 0, 1, 1)] * 20
    assert "garbled" in needs_ocr(words)
    assert (
        needs_ocr([Word("Statement of profit or loss for the year ended 30 June", 0, 0, 1, 1)])
        is None
    )


def test_words_to_text_groups_lines_by_position():
    words = [
        Word("1,234", 300, 100.5, 330, 110),
        Word("Revenue", 50, 100, 90, 110),
        Word("Cost", 50, 120, 70, 130),
    ]
    assert words_to_text(words) == "Revenue 1,234\nCost"


def test_parsed_page_round_trips_through_dict():
    page = ParsedPage(3, 595, 842, [Word("a", 1, 2, 3, 4)], TextSource.OCR, "scan", 88.0)
    assert ParsedPage.from_dict(page.to_dict()) == page
