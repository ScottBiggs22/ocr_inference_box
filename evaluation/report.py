"""Render a Markdown report from one or more run directories.

    python -m evaluation.report runs/<run> [runs/<run2> ...]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def pct(v, d=1):
    return "–" if v is None else f"{100 * v:.{d}f}%"


def num(v, d=2):
    return "–" if v is None else f"{v:.{d}f}"


def ci(c):
    return "" if not c else f" [{100 * c[0]:.1f}–{100 * c[1]:.1f}]"


COLS = [("numeric exact", "numeric_exact"), ("row recall", "row_recall"), ("row prec.", "row_precision"),
        ("grid TEDS", "grid_teds"), ("hdr recall", "header_recall"), ("desc CER", "description_cer"),
        ("silent err (row)", "silent_error_rate_row"), ("silent err (doc)", "silent_error_rate_doc")]


def render_report(run_dir: str | Path) -> str:
    run_dir = Path(run_dir)
    man = json.loads((run_dir / "manifest.json").read_text())
    met = json.loads((run_dir / "metrics.json").read_text())
    L = [f"## {man['backend']} on `{man['split']}`  (`{man['run_id']}`)", ""]
    L.append(f"- pages scored: {man['pages']}  |  DPI {man['dpi']}  |  effort {man.get('effort')}  |  "
             f"git {man['git']['sha'][:8]}{' (dirty)' if man['git']['dirty'] else ''}  |  {man['platform']}")
    if man.get("limit_pages"):
        L.append(f"- **pilot: first {man['limit_pages']} pages per document; document-level checks are unreliable**")
    L.append(f"- spent ${man['spent_usd']:.3f}, wall {man['wall_s']}s" + (" (**spend cap hit: run incomplete**)" if man.get("spend_cap_hit") else ""))
    if man.get("price_note"):
        L.append(f"- {man['price_note']}")
    L.append("- Synthetic statements: indicative of pipeline behaviour, not of real-world accuracy.")
    L += ["", "### By cut (pooled; brackets = 95% bootstrap CI over documents, shown when >= 3 documents)", "",
          "| cut | docs | " + " | ".join(c for c, _ in COLS) + " | failed pages |", "|---|---|" + "---|" * (len(COLS) + 1)]
    for name, c in met["cuts"].items():
        m = c["metrics"]
        cells = []
        for _, k in COLS:
            v = m.get(k)
            cells.append((num(v, 3) if k in ("grid_teds", "description_cer") else pct(v, 2 if "silent" in k else 1))
                         + (ci(c["ci"].get(k)) if k in c["ci"] else ""))
        L.append(f"| {name} | {c['n_docs']} | " + " | ".join(cells) + f" | {m['pages_failed']}/{m['pages']} |")

    L += ["", "### Numeric exact match by column and other counts", "",
          "| cut | debit | credit | balance | date exact | ref exact | col-shift cells | wrong values / total | silent share of errors (row / doc) |",
          "|---|---|---|---|---|---|---|---|---|"]
    for name, c in met["cuts"].items():
        m = c["metrics"]
        L.append(f"| {name} | {pct(m['numeric_exact_debit'])} | {pct(m['numeric_exact_credit'])} | {pct(m['numeric_exact_balance'])} | "
                 f"{pct(m['date_exact'])} | {pct(m['reference_exact'])} | {m['column_shift_cells']} | "
                 f"{m['wrong_values']}/{m['values_total']} | {pct(m['silent_share_of_errors_row'])} / {pct(m['silent_share_of_errors_doc'])} |")

    L += ["", "### Operational", "", "| cut | s/page | in tok | out tok | cost $ | $/1000 pages |", "|---|---|---|---|---|---|"]
    for name, c in met["cuts"].items():
        m = c["metrics"]
        L.append(f"| {name} | {num(m.get('seconds_per_page'))} | {m.get('input_tokens', 0)} | {m.get('output_tokens', 0)} | "
                 f"{num(m.get('cost_usd'), 3)} | {num(m.get('cost_per_1000_pages'), 1)} |")

    L += ["", "### Per document", "", "| doc | variant | pages | numeric exact | row recall | row prec. | silent (row) | silent (doc) | flags |",
          "|---|---|---|---|---|---|---|---|---|"]
    for d in met["per_doc"]:
        s = d["summary"]
        L.append(f"| {d['doc']} | {d['variant']} | {s['pages']} | {pct(s['numeric_exact'])} | {pct(s['row_recall'])} | "
                 f"{pct(s['row_precision'])} | {pct(s['silent_error_rate_row'], 2)} | {pct(s['silent_error_rate_doc'], 2)} | "
                 f"{len(d['flags'])} |")
    L += ["", "Notes: silent errors count wrong numeric values (amounts, balances) that no validator flagged; "
          "'row' = flag on that row (or the next) or its page; 'doc' = any flag anywhere in the document. "
          "Validators receive the true locale (separators); a real pipeline must infer it. "
          "Uncertain label lines are excluded from scoring (none at present)."]
    return "\n".join(L)


if __name__ == "__main__":
    for r in sys.argv[1:]:
        print(render_report(r))
        print()
