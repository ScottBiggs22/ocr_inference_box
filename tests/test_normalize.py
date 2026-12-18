from decimal import Decimal

import pytest

from src.normalize import parse_amount, parse_date, norm_text


@pytest.mark.parametrize("raw,th,dec,want", [
    ("1,234.56", ",", ".", "1234.56"), ("1.234,56", ".", ",", "1234.56"),
    ("1 234,56", " ", ",", "1234.56"), ("1 234,56", " ", ",", "1234.56"),
    ("1'234.56", "'", ".", "1234.56"), ("1,23,456.00", ",", ".", "123456.00"),
    ("1,234", ",", ".", "1234"), ("-1,234.56", ",", ".", "-1234.56"),
    ("(1,234.56)", ",", ".", "-1234.56"), ("1,234.56-", ",", ".", "-1234.56"),
    ("£ 4,691.26", ",", ".", "4691.26"), ("S$ 4,691.26", ",", ".", "4691.26"),
    ("kr 1 234,00", " ", ",", "1234.00"), ("CHF 1'234.50", "'", ".", "1234.50"),
    ("١٬٢٣٤", None, None, "1234"),
])
def test_hinted(raw, th, dec, want):
    assert parse_amount(raw, th, dec) == Decimal(want)


@pytest.mark.parametrize("raw,want", [
    ("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("1 234,56", "1234.56"),
    ("1'234.56", "1234.56"), ("12.5", "12.5"), ("(12,5)", "-12.5"),
])
def test_inferred(raw, want):
    assert parse_amount(raw) == Decimal(want)


def test_blank_is_none_not_zero():
    assert parse_amount("") is None and parse_amount(None) is None and parse_amount("  ") is None
    assert parse_amount("-") is None          # a dash is not zero


def test_dates():
    assert parse_date("02 Dec 2024", "%d %b %Y").isoformat() == "2024-12-02"
    assert parse_date("garbage", "%d %b %Y") is None


def test_norm_text_spaces():
    assert norm_text("1 234,56") == norm_text("1 234,56")


def test_roundtrip_all_label_rows(labels):
    """Every printed amount in every document parses back to the generator's number."""
    n = 0
    for lab in labels.values():
        nf = lab["number_format"]
        for p in lab["pages"]:
            for r in p["lines"]:
                if r["kind"] == "txn":
                    raw = r["debit_raw"] or r["credit_raw"]
                    assert abs(parse_amount(raw, nf["thousands"], nf["decimal"])) == abs(Decimal(str(r["amount"]))), (lab["doc"], raw)
                    n += 1
                assert parse_amount(r["balance_raw"], nf["thousands"], nf["decimal"]) == Decimal(str(r["balance"])), (lab["doc"], r["balance_raw"])
    assert n == 5865
