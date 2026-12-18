import copy
import random

from evaluation import metrics as M
from tests.conftest import preds_from_labels


def _score(lab, preds):
    return M.pool([M.score_doc(lab, preds, lab["doc"], "pdf")])


def test_oracle_scores_perfect(labels):
    lab = labels["GB_Harrowgate_24m"]
    s = _score(lab, preds_from_labels(lab))
    assert s["numeric_exact"] == 1.0 and s["row_recall"] == 1.0 and s["row_precision"] == 1.0
    assert s["grid_teds"] == 1.0 and s["header_recall"] == 1.0 and s["description_cer"] == 0.0
    assert s["wrong_values"] == 0 and s["column_shift_cells"] == 0
    # the label's own tamper (balance_break) is not an extraction error
    assert s["silent_error_rate_row"] == 0.0


def test_column_shift_detected(labels):
    lab = labels["DE_Rheinwald_12m"]

    def swap(pn, rows, hdr):
        for r in rows:
            if r["kind"] == "txn":
                r["debit_raw"], r["credit_raw"] = r["credit_raw"], r["debit_raw"]
        return rows, hdr
    s = _score(lab, preds_from_labels(lab, swap))
    assert s["column_shift_cells"] > 200
    assert s["numeric_exact"] < 0.7 and s["row_recall"] == 1.0


def test_dropped_rows_hurt_recall_and_are_caught(labels):
    lab = labels["US_Cedar_36m"]

    def drop(pn, rows, hdr):
        return [r for i, r in enumerate(rows) if not (r["kind"] == "txn" and i % 10 == 5)], hdr
    s = _score(lab, preds_from_labels(lab, drop))
    assert 0.85 < s["row_recall"] < 0.95 and s["row_precision"] == 1.0


def test_silent_vs_flagged_error(labels):
    """A wrong digit in an amount that also breaks the running balance is flagged;
    changing amount AND balance consistently is a silent error."""
    lab = labels["US_Cedar_36m"]
    from decimal import Decimal

    def flagged(pn, rows, hdr):
        if pn == 2:
            rows[3]["debit_raw"] = "999.99"
            rows[3]["credit_raw"] = None
        return rows, hdr
    s = _score(lab, preds_from_labels(lab, flagged))
    assert s["wrong_values"] >= 1
    assert s["silent_error_rate_row"] == 0.0     # chain break caught it

    def silent(pn, rows, hdr):
        if pn == 2:
            # find first txn: change its amount and fix this and ALL later balances on the page consistently
            idx = next(i for i, r in enumerate(rows) if r["kind"] == "txn")
            old = Decimal(str(rows[idx]["amount"]))
            delta = Decimal("10.00")
            r = rows[idx]
            # keep it simple: make it a credit/debit change of 10 and shift balances of this page + page carried
            raw = (r["debit_raw"] or r["credit_raw"]).replace(",", "")
            new = Decimal(raw) + delta
            fmt = f"{new:,.2f}"
            if r["debit_raw"]:
                r["debit_raw"] = fmt
                shift = -delta
            else:
                r["credit_raw"] = fmt
                shift = delta
            for rr in rows[idx:]:
                b = Decimal(rr["balance_raw"].replace(",", "")) + shift
                rr["balance_raw"] = f"{b:,.2f}"
        return rows, hdr
    preds = preds_from_labels(lab, silent)
    s2 = _score(lab, preds)
    assert s2["wrong_values"] > 0
    # page continuity / later pages / summary may or may not flag; row-level flags on page 2 rows must not
    assert s2["silent_error_rate_row"] > 0
