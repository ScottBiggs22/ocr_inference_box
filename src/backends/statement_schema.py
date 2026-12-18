"""Statement transcription prompt and JSON schema, shared by every model backend.

Kept verbatim from the first Claude baseline so PROMPT_SHA (and the on-disk
response cache keyed on it) stays valid across backends.
"""
from __future__ import annotations

import hashlib
import json

HEADER_KEYS = ["bank_name", "account_holder", "account_number", "branch_or_sort", "period", "statement_date",
               "currency", "summary_opening", "summary_credits", "summary_debits", "summary_closing"]
_S = {"type": "string"}
SCHEMA = {
    "type": "object",
    "properties": {
        "header": {"type": "object", "properties": {k: _S for k in HEADER_KEYS},
                   "required": HEADER_KEYS, "additionalProperties": False},
        "rows": {"type": "array", "items": {
            "type": "object",
            "properties": {"kind": {"type": "string", "enum": ["opening", "brought", "txn", "carried", "closing"]},
                           "label": _S, "date": _S, "description": _S, "reference": _S,
                           "debit": _S, "credit": _S, "balance": _S},
            "required": ["kind", "label", "date", "description", "reference", "debit", "credit", "balance"],
            "additionalProperties": False}},
    },
    "required": ["header", "rows"], "additionalProperties": False,
}

PROMPT = """This image is one page of a bank statement. Transcribe it into the JSON schema.

Rules:
- Copy every value EXACTLY as printed, character for character: keep thousands separators, decimal marks, minus signs, spaces and currency symbols. Do not normalise, reformat, translate or recompute anything.
- "rows" lists every line of the transaction table in reading order, top to bottom. Use kind "txn" for transactions. The first line of the table is the opening balance (kind "opening", first page) or the balance brought forward (kind "brought"); the last line is the balance carried forward (kind "carried") or the closing balance (kind "closing"). For those marker lines put the printed wording in "label" and the printed balance in "balance".
- Put an amount in "debit" or "credit" according to the column it is printed under, without a sign unless one is printed. Use "" for any cell that is empty or not present.
- "description" is the printed text, even if it looks cut off. "reference" is the printed reference code.
- "header" holds the account details and the four summary figures from the top of the page (summary values with their printed currency symbol). Use "" for any header field that does not appear on this page.
- Do not add, skip, merge or repeat rows, and do not infer values you cannot read; use "" instead."""

PROMPT_SHA = hashlib.sha256((PROMPT + json.dumps(SCHEMA, sort_keys=True)).encode()).hexdigest()[:12]


def rows_from_schema_json(data: dict) -> tuple[list[dict], dict]:
    """Schema-constrained model JSON -> (statement rows, non-empty header fields)."""
    rows = []
    for r in data.get("rows", []):
        rows.append(dict(kind=r["kind"], label=r["label"] or None, date_raw=r["date"] or None,
                         description=r["description"] or None, reference=r["reference"] or None,
                         debit_raw=r["debit"] or None, credit_raw=r["credit"] or None,
                         balance_raw=r["balance"] or None))
    header = {k: v for k, v in (data.get("header") or {}).items() if v}
    return rows, header
