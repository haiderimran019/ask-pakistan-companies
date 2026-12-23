"""Parse numbers and unit headers the way Pakistani financial statements print them.

- `1,234,567` -> 1234567;  `(1,234,567)` -> -1234567 (brackets mean negative)
- a hyphen, en dash, em dash or `nil` -> 0 (a dash in a statement column means zero)
- `1,234.5` is allowed; `12.1` in the note column is a note reference, not a value
- Unit headers: "Rupees", "Rs. '000", "(Rupees in thousand)", "Rupees in million"

Values are Decimals, never floats: 1,234,567,890 must stay exact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

DASHES = {"-", "\u2013", "\u2014", "\u2012", "\u2212", "--", "nil", "Nil", "NIL"}
_NUM = re.compile(r"^\(?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?$|^\(?-?\d+(?:\.\d+)?\)?$")


@dataclass(frozen=True)
class ParsedNumber:
    value: Decimal
    raw: str
    negative: bool
    is_dash: bool = False


def parse_number(token: str) -> ParsedNumber | None:
    raw = token.strip()
    t = raw.replace("\u00a0", "").replace(" ", "")
    if t in DASHES:
        return ParsedNumber(Decimal(0), raw, negative=False, is_dash=True)
    t = t.rstrip("*")  # footnote markers
    if not _NUM.match(t):
        return None
    negative = (t.startswith("(") and t.endswith(")")) or t.startswith("-")
    digits = t.strip("()").lstrip("-").replace(",", "")
    try:
        value = Decimal(digits)
    except InvalidOperation:
        return None
    return ParsedNumber(-value if negative else value, raw, negative)


def looks_like_note_ref(token: str) -> bool:
    """Note references: '12', '12.1', '5 & 6' style tokens in the note column."""
    return bool(re.fullmatch(r"\d{1,2}(?:\.\d{1,2}){0,2}", token.strip()))


_UNIT_PATTERNS: list[tuple[re.Pattern[str], int]] = [
    (
        re.compile(
            r"(rupees|rs\.?|pkr)\s*(in\s*)?\(?\s*million|\(\s*rs\.?\s*m\s*\)|rs\.?\s*m\b", re.I
        ),
        1_000_000,
    ),
    (
        re.compile(
            r"(rupees|rs\.?|pkr)\s*(in\s*)?\(?\s*['\u2019\u2018`]?\s*000|"
            r"(rupees|rs\.?|pkr)\s*(in\s*)?thousand",
            re.I,
        ),
        1_000,
    ),
    # Plain rupees: "Rupees" alone, "(Rupees)", or "Note Rupees Rupees" over the columns.
    # Only safe because callers pass the table header, not the whole page.
    (re.compile(r"(?<![a-z])(rupees|rs\.|pkr)(?![a-z])", re.I), 1),
]


def detect_unit_scale(text: str) -> int | None:
    """Return 1, 1000 or 1_000_000 from a statement's unit header, or None if not found.

    Checked in order (million, thousand, plain rupees) so "Rupees in '000" is not read as
    plain "Rupees".
    """
    for pattern, scale in _UNIT_PATTERNS:
        if pattern.search(text):
            return scale
    return None
