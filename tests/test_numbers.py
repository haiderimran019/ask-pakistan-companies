from decimal import Decimal

import pytest

from apc.extract.numbers import detect_unit_scale, looks_like_note_ref, parse_number


@pytest.mark.parametrize(
    ("token", "value", "negative"),
    [
        ("1,234,567", Decimal("1234567"), False),
        ("(1,234,567)", Decimal("-1234567"), True),
        ("-1,234", Decimal("-1234"), True),
        ("1,234.50", Decimal("1234.50"), False),
        ("987", Decimal("987"), False),
        ("12,345*", Decimal("12345"), False),
        ("1,234,567,890,123", Decimal("1234567890123"), False),
    ],
)
def test_parse_number(token, value, negative):
    n = parse_number(token)
    assert n is not None and n.value == value and n.negative is negative


@pytest.mark.parametrize("token", ["-", "\u2013", "\u2014", "nil", "Nil"])
def test_dashes_mean_zero(token):
    n = parse_number(token)
    assert n.value == 0 and n.is_dash


@pytest.mark.parametrize("token", ["Revenue", "2026-06-30", "12,34", "1,2345", "(abc)", "", "Rs."])
def test_non_numbers_rejected(token):
    assert parse_number(token) is None


def test_values_are_exact_decimals():
    assert parse_number("123,456,789,012,345").value == Decimal("123456789012345")


@pytest.mark.parametrize(
    ("token", "is_note"),
    [("12", True), ("12.1", True), ("5.2.3", True), ("1,234", False), ("2026", False)],
)
def test_note_references(token, is_note):
    assert looks_like_note_ref(token) is is_note


@pytest.mark.parametrize(
    ("header", "scale"),
    [
        ("Note 2026 2025\n(Rupees in '000)", 1000),
        ("Rupees in \u2018000", 1000),
        ("(Rs. '000)", 1000),
        ("Rupees in thousand", 1000),
        ("(Rupees in million)", 1_000_000),
        ("Rs. in million", 1_000_000),
        ("Note 2026 2025\nRupees", 1),
        ("(Rupees)", 1),
        ("Statement of profit or loss", None),
    ],
)
def test_detect_unit_scale(header, scale):
    assert detect_unit_scale(header) == scale
