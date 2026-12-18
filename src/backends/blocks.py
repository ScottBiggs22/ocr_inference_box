"""Layout blocks (label, bbox, content) -> ParsedPage. Shared by every Paddle-style backend."""
from __future__ import annotations

from src.backends.base import Block, PageMeta, ParsedPage, rows_to_html
from src.backends.table_rows import grid_to_statement_rows, parse_table_text


def blocks_to_page(blocks: list[dict], meta: PageMeta, latency: float, extra_raw: dict | None = None,
                   usage: dict | None = None) -> ParsedPage:
    rows: list[dict] = []
    for b in blocks:
        if b["label"] == "table" and b["content"]:
            got = grid_to_statement_rows(parse_table_text(b["content"]), meta.page)
            # the transaction table is the one with reference-bearing rows; account-info and
            # summary tables on page 1 are tables too and must not become statement rows
            if any(r["kind"] == "txn" for r in got):
                rows += got
    # a table split across blocks must not produce a second 'opening/brought' marker
    seen_first = False
    for r in rows:
        if r["kind"] in ("opening", "brought"):
            if seen_first:
                r["kind"] = "carried"
            seen_first = True
    out = [Block("table", 0, None, None, rows_to_html(rows), rows)] if rows else []
    err = None if rows else "no transaction table found"
    return ParsedPage(meta.page, out, {"blocks": blocks, **(extra_raw or {})}, latency, error=err,
                      usage=usage or dict(input_tokens=0, output_tokens=0, cost_usd=0.0))
