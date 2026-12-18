"""Stable parser interface. Nothing outside src/backends may import a model library."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from PIL import Image


@dataclass
class PageMeta:
    doc: str
    variant: str          # "pdf" (born-digital render) or "scan"
    page: int             # 1-based
    dpi: int = 200
    language: str = "en"


@dataclass
class Block:
    type: str                         # text | table | heading | footnote | figure
    reading_order: int = 0
    bbox: tuple[float, float, float, float] | None = None   # provenance; not produced yet
    text: str | None = None
    html: str | None = None           # tables are HTML
    rows: list[dict] | None = None    # structured statement rows for table blocks


@dataclass
class ParsedPage:
    page: int
    blocks: list[Block]
    raw: dict                         # backend raw output, kept for debugging
    latency_s: float
    header: dict = field(default_factory=dict)   # page-level fields as printed (raw strings)
    error: str | None = None          # set when the backend failed on this page (counted, never dropped)
    usage: dict = field(default_factory=dict)    # tokens / cost, when the backend reports them

    @property
    def rows(self) -> list[dict]:
        out: list[dict] = []
        for b in self.blocks:
            if b.type == "table" and b.rows:
                out.extend(b.rows)
        return out


class ParserBackend(Protocol):
    name: str

    def parse_page(self, image: Image.Image, page_meta: PageMeta) -> ParsedPage: ...


ROW_KEYS = ("kind", "label", "date_raw", "description", "reference", "debit_raw", "credit_raw", "balance_raw")


def rows_to_html(rows: list[dict], headers: tuple[str, ...] = ("Date", "Description", "Reference", "Debit", "Credit", "Balance")) -> str:
    """Render statement rows as an HTML table (no spans needed for these statements)."""
    from html import escape

    def cell(v):
        return f"<td>{escape(v or '')}</td>"

    head = "<tr>" + "".join(f"<th>{escape(h)}</th>" for h in headers) + "</tr>"
    body = []
    for r in rows:
        desc = r.get("description") or r.get("label") or ""
        body.append("<tr>" + cell(r.get("date_raw")) + cell(desc) + cell(r.get("reference"))
                    + cell(r.get("debit_raw")) + cell(r.get("credit_raw")) + cell(r.get("balance_raw")) + "</tr>")
    return "<table>" + head + "".join(body) + "</table>"
