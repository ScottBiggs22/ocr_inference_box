"""Cheap arithmetic / sequence validators for bank statements.

Operate on a *statement* dict (same shape for labels and extractions):
    {"number_format": {"thousands", "decimal"}, "date_format": str,
     "pages": [{"page": int, "header": {...raw...}, "rows": [row, ...]}]}
where a row has kind (opening|brought|txn|carried|closing), date_raw,
debit_raw, credit_raw, balance_raw (all raw strings as printed).

Flags are never silent: a flagged value is ``needs_review``. This is the
minimal set; M3 promotes and extends it to ``src/validate.py``.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from src.normalize import parse_amount, parse_date

MARKERS = ("opening", "brought", "carried", "closing")


@dataclass(frozen=True)
class Flag:
    page: int | None        # 1-based; None = document level
    row: int | None         # index within the page's rows; None = page/doc level
    check: str
    detail: str = ""


def _hints(st):
    nf = st.get("number_format") or {}
    return nf.get("thousands"), nf.get("decimal")


def _signed(row, th, dec):
    d = parse_amount(row.get("debit_raw"), th, dec)
    c = parse_amount(row.get("credit_raw"), th, dec)
    if c is not None and d is None:
        return c
    if d is not None and c is None:
        return -abs(d)
    return None


def validate(st: dict) -> list[Flag]:
    th, dec = _hints(st)
    flags: list[Flag] = []
    pages = sorted(st["pages"], key=lambda p: p["page"])
    prev_last_bal: Decimal | None = None
    prev_date = None
    credits_sum = Decimal(0)
    debits_sum = Decimal(0)
    first_marker_bal = None
    last_marker_bal = None

    for p in pages:
        rows = p.get("rows") or []
        pn = p["page"]
        prev_bal: Decimal | None = None
        for i, r in enumerate(rows):
            bal = parse_amount(r.get("balance_raw"), th, dec)
            kind = r.get("kind")
            if bal is None:
                flags.append(Flag(pn, i, "unparseable_balance", repr(r.get("balance_raw"))))
            if kind == "txn":
                amt = _signed(r, th, dec)
                if amt is None:
                    flags.append(Flag(pn, i, "missing_or_ambiguous_amount"))
                else:
                    if amt > 0:
                        credits_sum += amt
                    else:
                        debits_sum += -amt
                    if prev_bal is not None and bal is not None and prev_bal + amt != bal:
                        flags.append(Flag(pn, i, "running_balance", f"{prev_bal} {amt:+} != {bal}"))
                d = parse_date(r.get("date_raw"), st.get("date_format", ""))
                if d is not None:
                    if prev_date is not None and d < prev_date:
                        flags.append(Flag(pn, i, "date_order", f"{d} after {prev_date}"))
                    prev_date = max(d, prev_date) if prev_date else d
            elif kind in ("carried", "closing"):
                if prev_bal is not None and bal is not None and prev_bal != bal:
                    flags.append(Flag(pn, i, "running_balance", f"{kind} {bal} != last row {prev_bal}"))
            if kind in ("opening", "brought") and bal is not None and prev_last_bal is not None and pn > 1 \
                    and bal != prev_last_bal:
                flags.append(Flag(pn, i, "page_continuity", f"{bal} != previous page carried {prev_last_bal}"))
            if kind == "opening" and first_marker_bal is None:
                first_marker_bal = bal
            if bal is not None:
                prev_bal = bal
        marker_rows = [r for r in rows if r.get("kind") in ("carried", "closing")]
        if marker_rows:
            prev_last_bal = parse_amount(marker_rows[-1].get("balance_raw"), th, dec)
            if marker_rows[-1].get("kind") == "closing":
                last_marker_bal = prev_last_bal

    hdr = pages[0].get("header") if pages else {}
    if hdr:
        so, sc, sd, sz = (parse_amount(hdr.get(k), th, dec) for k in
                          ("summary_opening", "summary_credits", "summary_debits", "summary_closing"))
        if None not in (so, sc, sd, sz):
            if so + sc - sd != sz:
                flags.append(Flag(None, None, "summary_arithmetic", f"{so}+{sc}-{sd} != {sz}"))
            if credits_sum != sc or debits_sum != sd:
                flags.append(Flag(None, None, "totals_vs_summary",
                                  f"rows credits {credits_sum} debits {debits_sum} vs summary {sc} {sd}"))
        if so is not None and first_marker_bal is not None and so != first_marker_bal:
            flags.append(Flag(None, None, "summary_vs_opening_row"))
        if sz is not None and last_marker_bal is not None and sz != last_marker_bal:
            flags.append(Flag(None, None, "summary_vs_closing_row", f"{sz} != {last_marker_bal}"))
    return flags


def row_flagged(flags: list[Flag], page: int, row: int, include_neighbours: bool = True) -> bool:
    """A row is caught if any row-level flag lands on it (or, optionally, the row after it:
    a wrong balance breaks the chain on the next row too) or a page-level flag covers its page."""
    for f in flags:
        if f.page == page and f.row is None:
            return True
        if f.page == page and f.row is not None and (f.row == row or (include_neighbours and f.row == row + 1)):
            return True
    return False


def doc_flagged(flags: list[Flag]) -> bool:
    return bool(flags)


def statement_from_labels(lab: dict, include_uncertain: bool = True) -> dict:
    """Convert a label document to the validator/eval statement shape."""
    return {
        "number_format": lab["number_format"], "date_format": lab["date_format"],
        "pages": [{"page": p["page"], "header": p["header"], "rows": p["lines"]} for p in lab["pages"]],
    }
