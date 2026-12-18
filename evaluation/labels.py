"""Derive per-page, per-row ground-truth labels for the synthetic statements.

The shipped ``ground_truth.json`` is document-level only. The generator is
seeded, so the printed rows can be regenerated exactly (tampered values
included: labels describe what is *printed*, not what a clean statement would
say; tampering is an anomaly the validators must flag).

Two things the generator logic alone cannot give us are taken from the
born-digital PDF's text layer, used only to *build and verify labels*:
  * row descriptions (truncated at print time using font metrics);
  * an independent check that every printed row string matches.

Verification gates:
  * HARD: page count, transaction count, opening/credits/debits/closing must
    equal ``ground_truth.json``; the text layer must have the expected number
    of lines per page. Any failure aborts with a non-zero exit.
  * SOFT: a row whose derived strings do not match the text layer is marked
    ``uncertain`` and excluded from scoring.

Usage:  python -m evaluation.labels [--doc NAME ...] [--out data/labels]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

import pypdfium2 as pdfium

from evaluation.gen_loader import ROOT, load_generator

SYN = ROOT / "synthetic_statements"
DEFAULT_OUT = ROOT / "data" / "labels"


class LabelError(RuntimeError):
    pass


def _page_lines(pdf: pdfium.PdfDocument, pageno: int) -> list[str]:
    text = pdf[pageno].get_textpage().get_text_range()
    return [ln for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]


def _paginate(g, bank, rows):
    mm = g.mm
    W, H = bank["page"]
    row_h = 5.2 * mm
    first_cap = int(((H - 105 * mm) - 20 * mm) / row_h) - 1
    other_cap = int(((H - 50 * mm) - 20 * mm) / row_h) - 1
    pages = [rows[:first_cap]]
    i = first_cap
    while i < len(rows):
        pages.append(rows[i : i + other_cap])
        i += other_cap
    return pages


def derive_doc(g, bank: dict, gt: dict) -> dict:
    lab = g.L[bank["lang"]]
    nd = bank["fmt"][2]
    start, end, opening, rows = g.gen_transactions(bank)
    tinfo, tdata = g.apply_tamper(bank, opening, rows)
    acct, branch = g.acct_numbers(bank)
    issued = end + timedelta(days=g.random.Random(bank["id"]).randint(1, 3))
    df = lambda d: d.strftime(bank["datef"])
    fa = lambda v: g.fmt_amt(v, bank)
    credits = round(sum(x["amt"] for x in rows if x["amt"] > 0), nd)
    debits = round(-sum(x["amt"] for x in rows if x["amt"] < 0), nd)
    closing = rows[-1]["bal"]
    if tdata and "closing_delta" in tdata:
        closing = round(closing + tdata["closing_delta"], nd)

    pages = _paginate(g, bank, rows)

    # ---- HARD gates against the shipped document-level labels
    got = dict(pages=len(pages), transactions=len(rows), opening_balance=opening,
               total_credits=credits, total_debits=debits, closing_balance=closing)
    for k, v in got.items():
        if gt[k] != v:
            raise LabelError(f"{gt['file']}: derived {k}={v!r} != ground_truth {gt[k]!r}")

    pdf = pdfium.PdfDocument(str(SYN / "pdf" / gt["file"]))
    if len(pdf) != len(pages):
        raise LabelError(f"{gt['file']}: PDF has {len(pdf)} pages, derived {len(pages)}")

    sym = bank["sym"]
    header = {
        "bank_name": bank["bank"],
        "account_holder": bank["holder"],
        "account_number": acct,
        "branch_or_sort": branch,
        "period": f"{df(start)} – {df(end)}",
        "statement_date": df(issued),
        "currency": bank["cur"],
        "summary_opening": f"{sym} {fa(opening)}",
        "summary_credits": f"{sym} {fa(credits)}",
        "summary_debits": f"{sym} {fa(debits)}",
        "summary_closing": f"{sym} {fa(closing)}",
    }

    out_pages, gi, n_uncertain = [], 0, 0
    for pn, chunk in enumerate(pages, 1):
        tl = _page_lines(pdf, pn - 1)
        header_line = " ".join(lab[k] for k in ("date", "desc", "ref", "debit", "credit", "bal"))
        first_row = next((i for i, ln in enumerate(tl) if ln == header_line), None)
        if first_row is None:
            raise LabelError(f"{gt['file']} p{pn}: table header line not found in text layer")
        body = tl[first_row + 1 :]
        # drop footer lines (note, bank/ref, page x of y) which follow the closing/carried line
        marker_first = lab["brought"] if pn > 1 else lab["opening"]
        marker_last = lab["carried"] if pn < len(pages) else lab["closing"]
        want = 1 + len(chunk) + 1
        if len(body) < want:
            raise LabelError(f"{gt['file']} p{pn}: text layer has {len(body)} table lines, expected >= {want}")
        body = body[:want]

        prev_bal = opening if pn == 1 else pages[pn - 2][-1]["bal"]
        lines = []

        def marker(kind, label, bal, text):
            ok = text == f"{label} {fa(bal)}"
            return dict(kind=kind, label=label, balance_raw=fa(bal), balance=bal,
                        uncertain=not ok,
                        uncertain_reason=None if ok else f"text layer {text!r}")

        lines.append(marker("opening" if pn == 1 else "brought", marker_first, prev_bal, body[0]))
        for x, text in zip(chunk, body[1:-1]):
            gi += 1
            date_s, amt_s, bal_s = df(x["date"]), fa(abs(x["amt"])), fa(x["bal"])
            reason = None
            left, sep, right = text.partition(x["ref"])
            if not sep:
                reason = f"ref {x['ref']} not in text line {text!r}"
                desc = x["desc"]
            else:
                if not left.startswith(date_s + " "):
                    reason = f"date {date_s!r} not at start of {text!r}"
                if right.strip() != f"{amt_s} {bal_s}":
                    reason = reason or f"amount/balance mismatch: text {right.strip()!r} vs {amt_s} {bal_s}"
                desc = left[len(date_s) + 1 :].strip() if left.startswith(date_s + " ") else x["desc"]
                # printed description must be a prefix of the generated one
                if not x["desc"].startswith(desc):
                    reason = reason or f"description {desc!r} not a prefix of {x['desc']!r}"
            neg = x["amt"] < 0
            lines.append(dict(
                kind="txn", global_index=gi, date_raw=date_s, description=desc,
                reference=x["ref"], debit_raw=amt_s if neg else None,
                credit_raw=None if neg else amt_s, balance_raw=bal_s,
                amount=x["amt"], balance=x["bal"], category=x["kind"],
                uncertain=reason is not None, uncertain_reason=reason))
        last_bal = chunk[-1]["bal"] if pn < len(pages) else closing
        lines.append(marker("carried" if pn < len(pages) else "closing", marker_last, last_bal, body[-1]))

        n_uncertain += sum(1 for ln in lines if ln["uncertain"])
        out_pages.append(dict(page=pn, header=header if pn == 1 else {}, lines=lines))

    if header["account_number"] not in "\n".join(_page_lines(pdf, 0)):
        raise LabelError(f"{gt['file']}: account number not found in page-1 text layer")

    return dict(
        doc=gt["file"][:-4], file=gt["file"], scanned_file=gt["scanned_file"],
        country=bank["country"], language=bank["lang"], currency=bank["cur"],
        layout=bank["layout"], font_family=bank["font"], page_size=gt["page_size"],
        number_format=dict(thousands=bank["fmt"][0], decimal=bank["fmt"][1],
                           decimals=bank["fmt"][2], india_grouping=bank["fmt"][3]),
        date_format=bank["datef"], symbol=sym,
        pages_total=len(pages), transactions=len(rows),
        summary=dict(opening=opening, credits=credits, debits=debits, closing=closing),
        tamper=dict(type=tinfo["type"], detail=tinfo["detail"], row=tinfo.get("row")),
        n_uncertain=n_uncertain, pages=out_pages)


def derive_all(docs: list[str] | None = None, out: Path = DEFAULT_OUT) -> list[dict]:
    g = load_generator()
    gts = {r["bank_id"]: r for r in json.loads((SYN / "ground_truth.json").read_text(encoding="utf-8"))}
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for bank in g.BANKS:
        gt = gts[bank["id"]]
        if docs and gt["file"][:-4] not in docs:
            continue
        lab = derive_doc(g, bank, gt)
        (out / f"{lab['doc']}.json").write_text(
            json.dumps(lab, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        results.append(lab)
    return results


def load_labels(doc: str, root: Path = DEFAULT_OUT) -> dict:
    return json.loads((root / f"{doc}.json").read_text(encoding="utf-8"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--doc", nargs="*", help="document names without .pdf (default: all)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    try:
        res = derive_all(a.doc, a.out)
    except LabelError as e:
        print(f"LABEL GATE FAILED: {e}", file=sys.stderr)
        return 1
    tot_rows = sum(r["transactions"] for r in res)
    tot_unc = sum(r["n_uncertain"] for r in res)
    for r in res:
        print(f"{r['doc']:26} pages={r['pages_total']:>3} tx={r['transactions']:>4} "
              f"uncertain={r['n_uncertain']:>3} tamper={r['tamper']['type']}")
    print(f"OK: {len(res)} docs, {tot_rows} transactions, {tot_unc} uncertain lines -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
