"""Number and date normalisation for financial documents.

Every value keeps its ``raw`` string; these functions only derive ``value``.
Never coerce a missing value to zero: blank input returns ``None``.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# Arabic-Indic and Eastern Arabic-Indic digits -> Western (kept for the deferred Arabic work)
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_SPACES = "     "
_NEG_CHARS = "-−–"


def norm_text(s: str | None) -> str:
    """Compare-friendly text: NFKC, unify space variants, collapse runs."""
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", s).translate(_DIGITS)
    return re.sub(r"\s+", " ", s).strip()


def parse_amount(raw: str | None, thousands: str | None = None, decimal: str | None = None) -> Decimal | None:
    """Parse a printed amount. Pass locale hints when known (preferred).

    Handles leading/trailing minus, parentheses negatives, currency symbols and
    letters, and any space variant as a thousands separator. Without hints the
    decimal mark is inferred; a lone separator followed by exactly three digits
    is treated as a thousands separator (ambiguous by nature: prefer hints).
    """
    if raw is None:
        return None
    s = unicodedata.normalize("NFKC", raw).translate(_DIGITS).strip()
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = s.strip()
    if s and s[0] in _NEG_CHARS:
        neg, s = True, s[1:]
    elif s and s[-1] in _NEG_CHARS:
        neg, s = True, s[:-1]
    s = re.sub(r"[^0-9.,'’\s]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not re.search(r"\d", s):
        return None
    if thousands is not None or decimal is not None:
        th = thousands or ""
        if th.strip() == "" and th != "":
            s = s.replace(" ", "")
        elif th:
            s = s.replace(th, "")
        if decimal and decimal != ".":
            s = s.replace(decimal, ".")
        s = s.replace(" ", "")
    else:
        s = s.replace(" ", "").replace("'", "").replace("’", "")
        if "." in s and "," in s:
            dec = "." if s.rfind(".") > s.rfind(",") else ","
            other = "," if dec == "." else "."
            s = s.replace(other, "").replace(dec, ".")
        else:
            for sep in (",", "."):
                if sep in s:
                    parts = s.split(sep)
                    if len(parts) > 2 or len(parts[-1]) == 3:
                        s = "".join(parts)          # thousands separator
                    else:
                        s = ".".join(parts)         # decimal mark
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if neg else v


def parse_date(raw: str | None, fmt: str) -> date | None:
    if not raw:
        return None
    try:
        return datetime.strptime(norm_text(raw), fmt).date()
    except ValueError:
        return None


def amounts_equal(a: Decimal | None, b: Decimal | None) -> bool:
    return a is not None and b is not None and a == b
