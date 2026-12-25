import pytest

from apc.parse.pdf import ParsedPage, Word, parse_pdf, unusable_reason, words_to_text
from tests.pdf_factory import make_pdf


def test_words_have_top_left_boxes_in_pdf_points():
    pdf = make_pdf([["Revenue 1,234", "Cost of sales (567)", "Statement of profit or loss"]])
    [page] = parse_pdf(pdf)
    assert (page.width, page.height) == (595, 842)
    revenue = next(w for w in page.words if w.text == "Revenue")
    # make_pdf starts text at y=800 from the bottom => about 42pt from the top.
    assert 25 < revenue.top < 45 and revenue.x0 == pytest.approx(50, abs=1)
    assert revenue.x0 < revenue.x1 and revenue.top < revenue.bottom
    assert page.text.splitlines() == [
        "Revenue 1,234",
        "Cost of sales (567)",
        "Statement of profit or loss",
    ]


def test_blank_page_keeps_no_words():
    [page] = parse_pdf(make_pdf([[]]))
    assert page.words == []
    assert "native characters" in unusable_reason([])


def test_pages_are_numbered_from_one():
    pages = parse_pdf(make_pdf([["page one " * 10], ["page two " * 10]]))
    assert [p.page_no for p in pages] == [1, 2]


def test_garbled_text_layer_is_unusable():
    words = [Word("(cid:12)(cid:7)(cid:44)", 0, 0, 1, 1)] * 20
    assert "garbled" in unusable_reason(words)
    assert (
        unusable_reason(
            [Word("Statement of profit or loss for the year ended 30 June", 0, 0, 1, 1)]
        )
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
    page = ParsedPage(3, 595, 842, [Word("a", 1, 2, 3, 4)])
    assert ParsedPage.from_dict(page.to_dict()) == page


def test_pages_cached_with_ocr_fields_still_load():
    old = {
        "page_no": 3,
        "width": 595,
        "height": 842,
        "words": [{"text": "a", "x0": 1, "top": 2, "x1": 3, "bottom": 4, "conf": None}],
        "source": "native",
        "ocr_reason": None,
        "ocr_confidence": None,
    }
    assert ParsedPage.from_dict(old) == ParsedPage(3, 595, 842, [Word("a", 1, 2, 3, 4)])
