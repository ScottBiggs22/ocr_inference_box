"""Scoring: align extracted rows to labels, count cell-level correctness, silent errors.

All scorers return *counts* (correct/total) so that cuts can be pooled (micro
average) and bootstrapped over documents instead of averaging ratios.

Definitions (see README):
  * numeric exact match   parsed Decimal equal to label (locale hints from the label doc)
  * raw exact match       whitespace/NFKC-normalised string equal to label
  * row recall/precision  label rows matched to an extracted row / extracted rows matched to a label
  * column shift          amount value right but in the wrong (debit vs credit) column
  * grid TEDS-lite        1 - normalised edit distance over the table treated as a grid of cells
                          (an approximation of TEDS: these statements have no merged cells)
  * silent error          a wrong numeric value (amount or balance) whose row no validator flagged;
                          reported at row level (strict) and document level (lenient: any flag
                          anywhere in the document counts as caught)
"""
from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from evaluation import validators as V
from src.normalize import norm_text, parse_amount

NUM_FIELDS = ("debit", "credit", "balance")
TXT_FIELDS = ("date", "description", "reference")
ALL_FIELDS = ("date", "description", "reference", "debit", "credit", "balance")
_RAW = {"date": "date_raw", "description": "description", "reference": "reference",
        "debit": "debit_raw", "credit": "credit_raw", "balance": "balance_raw"}


def _v(row, field_):
    return (row or {}).get(_RAW[field_])


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# ----------------------------------------------------------------- alignment
def _sim(lab: dict, pred: dict) -> float:
    lk, pk = lab.get("kind"), pred.get("kind")
    lm, pm = lk != "txn", pk != "txn"
    if lm != pm:
        return 0.0
    bal = SequenceMatcher(None, norm_text(lab.get("balance_raw")), norm_text(pred.get("balance_raw"))).ratio()
    if lm:
        return 0.5 + 0.5 * bal if lk == pk else 0.3 + 0.4 * bal
    ref = SequenceMatcher(None, norm_text(lab.get("reference")), norm_text(pred.get("reference"))).ratio()
    date = 1.0 if norm_text(lab.get("date_raw")) == norm_text(pred.get("date_raw")) else 0.0
    la = lab.get("debit_raw") or lab.get("credit_raw")
    pa = pred.get("debit_raw") or pred.get("credit_raw")
    amt = SequenceMatcher(None, norm_text(la), norm_text(pa)).ratio()
    return (2 * ref + date + amt + bal) / 5


def align(labels: list[dict], preds: list[dict], threshold: float = 0.45) -> list[tuple[int | None, int | None]]:
    """Needleman-Wunsch over similarity; returns (label_idx, pred_idx) pairs incl. unmatched (None)."""
    n, m = len(labels), len(preds)
    S = [[_sim(labels[i], preds[j]) for j in range(m)] for i in range(n)]
    H = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            s = S[i - 1][j - 1]
            H[i][j] = max(H[i - 1][j], H[i][j - 1], H[i - 1][j - 1] + (s if s >= threshold else -1))
    i, j, out = n, m, []
    while i > 0 and j > 0:
        s = S[i - 1][j - 1]
        if s >= threshold and abs(H[i][j] - (H[i - 1][j - 1] + s)) < 1e-9:
            out.append((i - 1, j - 1)); i -= 1; j -= 1
        elif abs(H[i][j] - H[i - 1][j]) < 1e-9:
            out.append((i - 1, None)); i -= 1
        else:
            out.append((None, j - 1)); j -= 1
    while i > 0:
        out.append((i - 1, None)); i -= 1
    while j > 0:
        out.append((None, j - 1)); j -= 1
    return out[::-1]


# ----------------------------------------------------------------- TEDS-lite
def _cells(row):
    out = []
    for f in ALL_FIELDS:
        v = _v(row, f)
        if f == "description" and not v:
            v = (row or {}).get("label")
        out.append(norm_text(v))
    return out


def _row_dist(a: list[str], b: list[str]) -> float:
    tot = sum(max(len(x), len(y)) for x, y in zip(a, b))
    return 0.0 if tot == 0 else sum(levenshtein(x, y) for x, y in zip(a, b)) / tot


def grid_teds(labels: list[dict], preds: list[dict]) -> float:
    A, B = [_cells(r) for r in labels], [_cells(r) for r in preds]
    n, m = len(A), len(B)
    if max(n, m) == 0:
        return 1.0
    prev = [float(j) for j in range(m + 1)]
    for i in range(1, n + 1):
        cur = [float(i)]
        for j in range(1, m + 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + _row_dist(A[i - 1], B[j - 1])))
        prev = cur
    return 1.0 - prev[-1] / max(n, m)


# ----------------------------------------------------------------- per-doc scoring
@dataclass
class DocScore:
    doc: str
    variant: str
    counts: Counter = field(default_factory=Counter)
    teds_sum: float = 0.0
    teds_n: int = 0
    flags: list = field(default_factory=list)
    ops: dict = field(default_factory=dict)

    def to_dict(self):
        return dict(doc=self.doc, variant=self.variant, counts=dict(self.counts),
                    teds_sum=self.teds_sum, teds_n=self.teds_n, ops=self.ops,
                    flags=[f.check for f in self.flags])


def score_doc(lab: dict, preds: dict[int, dict], doc: str, variant: str) -> DocScore:
    """preds: page -> {"header": {...}, "rows": [...], "error": str|None, "latency_s", "usage"}."""
    ds = DocScore(doc, variant)
    c = ds.counts
    nf = lab["number_format"]
    th, dec = nf["thousands"], nf["decimal"]
    pred_stmt = {"number_format": nf, "date_format": lab["date_format"], "pages": []}
    for lp in lab["pages"]:
        pn = lp["page"]
        pp = preds.get(pn) or {"header": {}, "rows": [], "error": "missing page"}
        pred_stmt["pages"].append({"page": pn, "header": pp.get("header") or {}, "rows": pp.get("rows") or []})
    flags = V.validate(pred_stmt)
    ds.flags = flags
    doc_has_flag = V.doc_flagged(flags)

    for lp in lab["pages"]:
        pn = lp["page"]
        pp = preds.get(pn) or {}
        prow = pp.get("rows") or []
        c["pages"] += 1
        if pp.get("error"):
            c["pages_failed"] += 1
        # score only certain label lines; uncertain ones are excluded from scoring (plan rule)
        lrows_all = lp["lines"]
        keep_idx = [i for i, r in enumerate(lrows_all) if not r.get("uncertain")]
        lrows = [lrows_all[i] for i in keep_idx]
        pairs = align(lrows, prow)

        matched_pred = set()
        for li, pj in pairs:
            if li is None:
                c["rows_extra"] += 1
                continue
            lr = lrows[li]
            is_txn = lr["kind"] == "txn"
            c["rows_label"] += 1
            if pj is None:
                c["rows_missed"] += 1
                if is_txn:
                    for f in NUM_FIELDS:
                        if _v(lr, f) is not None:
                            c[f"num_total_{f}"] += 1; c["num_total"] += 1
                            c["silent_total"] += 1
                            c["wrong_values"] += 1
                            # a missing row is caught if the chain/page flags it
                            if V.row_flagged(flags, pn, min(li, max(len(prow) - 1, 0))) or doc_has_flag:
                                c["wrong_flagged_doc"] += 1
                            if V.row_flagged(flags, pn, min(li, max(len(prow) - 1, 0))):
                                c["wrong_flagged_row"] += 1
                    c["txn_missed"] += 1
                    c["txn_label"] += 1
                else:
                    c["marker_missed"] += 1
                continue
            matched_pred.add(pj)
            pr = prow[pj]
            c["rows_matched"] += 1
            if is_txn:
                c["txn_label"] += 1
                c["txn_matched"] += 1
                for f in ALL_FIELDS:
                    lv, pv = _v(lr, f), _v(pr, f)
                    if f in NUM_FIELDS:
                        if lv is None and pv in (None, ""):
                            continue            # blank cell correctly blank: not a cell
                        c[f"raw_total_{f}"] += 1
                        c[f"raw_ok_{f}"] += norm_text(lv) == norm_text(pv)
                        lval, pval = parse_amount(lv, th, dec), parse_amount(pv, th, dec)
                        ok = lval is not None and pval is not None and lval == pval
                        c[f"num_total_{f}"] += 1; c["num_total"] += 1
                        c[f"num_ok_{f}"] += ok; c["num_ok"] += ok
                        c["silent_total"] += 1
                        if not ok:
                            c["wrong_values"] += 1
                            rf = V.row_flagged(flags, pn, pj)
                            c["wrong_flagged_row"] += rf
                            c["wrong_flagged_doc"] += rf or doc_has_flag
                    else:
                        c[f"raw_total_{f}"] += 1
                        c[f"raw_ok_{f}"] += norm_text(lv) == norm_text(pv)
                        if f == "description":
                            a, b = lv or "", pv or ""
                            c["desc_edit"] += levenshtein(a, b); c["desc_chars"] += len(a)
                # column shift: right value, wrong column
                la, pa = lr.get("debit_raw"), pr.get("credit_raw")
                lc, pd = lr.get("credit_raw"), pr.get("debit_raw")
                for lv, pv in ((la, pa), (lc, pd)):
                    if lv and pv and parse_amount(lv, th, dec) == parse_amount(pv, th, dec):
                        c["column_shift"] += 1
                # chosen-row precision: fully-correct row
                row_ok = all(norm_text(_v(lr, f)) == norm_text(_v(pr, f)) for f in ("date", "reference", "debit", "credit", "balance"))
                c["txn_exact"] += row_ok
            else:
                lval, pval = parse_amount(lr.get("balance_raw"), th, dec), parse_amount(pr.get("balance_raw"), th, dec)
                ok = lval is not None and lval == pval
                c["marker_total"] += 1; c["marker_ok"] += ok
                c["num_total"] += 1; c["num_ok"] += ok; c["silent_total"] += 1
                if not ok:
                    c["wrong_values"] += 1
                    rf = V.row_flagged(flags, pn, pj)
                    c["wrong_flagged_row"] += rf
                    c["wrong_flagged_doc"] += rf or doc_has_flag
        c["rows_pred"] += len(prow)
        c["rows_pred_matched"] += len(matched_pred)

        t = grid_teds(lrows, prow)
        ds.teds_sum += t; ds.teds_n += 1

        # header fields (page 1 only)
        lh = lp.get("header") or {}
        ph = pp.get("header") or {}
        for k, lv in lh.items():
            c["hdr_label"] += 1
            pv = ph.get(k)
            if pv not in (None, ""):
                c["hdr_pred"] += 1
                ok = norm_text(pv) == norm_text(lv)
                c["hdr_ok"] += ok
        for k, pv in ph.items():
            if k not in lh and pv not in (None, ""):
                c["hdr_pred_extra"] += 1

    c["silent_errors_row"] = c["wrong_values"] - c["wrong_flagged_row"]
    c["silent_errors_doc"] = c["wrong_values"] - c["wrong_flagged_doc"]

    lat = [p.get("latency_s", 0.0) for p in preds.values()]
    ds.ops = dict(
        seconds=sum(lat), pages=len(lab["pages"]),
        input_tokens=sum((p.get("usage") or {}).get("input_tokens", 0) for p in preds.values()),
        output_tokens=sum((p.get("usage") or {}).get("output_tokens", 0) for p in preds.values()),
        cost_usd=sum((p.get("usage") or {}).get("cost_usd", 0.0) for p in preds.values()))
    return ds


# ----------------------------------------------------------------- aggregation
def _ratio(a, b):
    return None if not b else a / b


def summarize(counts: Counter, teds_sum: float = 0.0, teds_n: int = 0, ops: dict | None = None) -> dict:
    c = counts
    out = {
        "pages": c["pages"], "pages_failed": c["pages_failed"],
        "numeric_exact": _ratio(c["num_ok"], c["num_total"]),
        "numeric_exact_debit": _ratio(c["num_ok_debit"], c["num_total_debit"]),
        "numeric_exact_credit": _ratio(c["num_ok_credit"], c["num_total_credit"]),
        "numeric_exact_balance": _ratio(c["num_ok_balance"], c["num_total_balance"]),
        "row_recall": _ratio(c["rows_matched"], c["rows_label"]),
        "row_precision": _ratio(c["rows_pred_matched"], c["rows_pred"]),
        "txn_exact_row": _ratio(c["txn_exact"], c["txn_label"]),
        "date_exact": _ratio(c["raw_ok_date"], c["raw_total_date"]),
        "reference_exact": _ratio(c["raw_ok_reference"], c["raw_total_reference"]),
        "description_cer": _ratio(c["desc_edit"], c["desc_chars"]),
        "column_shift_cells": c["column_shift"],
        "grid_teds": _ratio(teds_sum, teds_n),
        "header_recall": _ratio(c["hdr_ok"], c["hdr_label"]),
        "header_precision": _ratio(c["hdr_ok"], c["hdr_pred"] + c["hdr_pred_extra"]),
        "wrong_values": c["wrong_values"], "values_total": c["silent_total"],
        "silent_error_rate_row": _ratio(c["silent_errors_row"], c["silent_total"]),
        "silent_error_rate_doc": _ratio(c["silent_errors_doc"], c["silent_total"]),
        "silent_share_of_errors_row": _ratio(c["silent_errors_row"], c["wrong_values"]),
        "silent_share_of_errors_doc": _ratio(c["silent_errors_doc"], c["wrong_values"]),
    }
    if ops:
        p = ops.get("pages") or 0
        out.update(seconds_per_page=_ratio(ops.get("seconds", 0), p),
                   input_tokens=ops.get("input_tokens", 0), output_tokens=ops.get("output_tokens", 0),
                   cost_usd=ops.get("cost_usd", 0.0),
                   cost_per_1000_pages=_ratio(ops.get("cost_usd", 0.0) * 1000, p))
    return out


def pool(scores: list[DocScore]) -> dict:
    c = Counter()
    ts = tn = 0
    ops = Counter()
    for s in scores:
        c.update(s.counts); ts += s.teds_sum; tn += s.teds_n
        for k, v in s.ops.items():
            ops[k] += v
    return summarize(c, ts, tn, dict(ops))


def bootstrap_ci(scores: list[DocScore], key: str, n: int = 2000, seed: int = 0, alpha: float = 0.05):
    """Bootstrap over documents for a pooled metric; None when fewer than 3 documents."""
    docs = sorted({(s.doc) for s in scores})
    if len(docs) < 3:
        return None
    by = {d: [s for s in scores if s.doc == d] for d in docs}
    rng = random.Random(seed)
    vals = []
    for _ in range(n):
        samp = [s for d in (rng.choice(docs) for _ in docs) for s in by[d]]
        v = pool(samp).get(key)
        if v is not None:
            vals.append(v)
    if not vals:
        return None
    vals.sort()
    return vals[int(alpha / 2 * len(vals))], vals[int((1 - alpha / 2) * len(vals)) - 1]
