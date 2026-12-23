"""Build ParsedPage objects from positioned text, for layout tests without PDFs."""

from apc.parse.pdf import ParsedPage, Word

CHAR_W = 5.0


def line(top: float, *cells: tuple[float, str]) -> list[Word]:
    """cells: (x0, text). Each space-separated token becomes one Word."""
    words = []
    for x0, text in cells:
        x = x0
        for tok in text.split():
            words.append(Word(tok, x, top, x + CHAR_W * len(tok), top + 9))
            x += CHAR_W * (len(tok) + 1)
    return words


def right(x1: float, top: float, text: str) -> list[Word]:
    """A right-aligned number ending at x1, as statements print them."""
    return [Word(text, x1 - CHAR_W * len(text), top, x1, top + 9)]


def page(page_no: int, *lines: list[Word], width: float = 595, height: float = 842) -> ParsedPage:
    return ParsedPage(page_no, width, height, [w for ln in lines for w in ln])


def statement_page(
    page_no: int,
    title: str,
    rows: list[tuple[str, str, str, str]],
    fy: int = 2026,
    unit: str = "(Rupees in '000)",
    company: str = "KOHAT CEMENT",
) -> ParsedPage:
    """A two-column statement: rows of (label, note, current, prior)."""
    ls = [
        line(40, (60, company)),
        line(55, (60, title)),
        line(70, (60, f"AS AT JUNE 30, {fy}")),
        line(100, (300, "Note")) + right(450, 100, str(fy)) + right(540, 100, str(fy - 1)),
        line(112, (400, unit)),
    ]
    top = 130.0
    for label, note, cur, prior in rows:
        ln = line(top, (60, label))
        if note:
            ln += line(top, (300, note))
        if cur:
            ln += right(450, top, cur)
        if prior:
            ln += right(540, top, prior)
        ls.append(ln)
        top += 14
    return page(page_no, *ls)
