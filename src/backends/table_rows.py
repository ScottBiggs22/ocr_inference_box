"""Table markup -> statement rows, shared by document parsers that emit tables.

Position-based: these statements always have six columns (date, description,
reference, debit, credit, balance), so columns are assigned by index. A model
that merges or drops columns therefore shows up as cell errors in the metrics,
which is the point. Rowspan is not handled (none occur in these statements);
colspan pads with empty cells so later columns keep their index.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

_REF = re.compile(r"^[A-Z]{2}\d{9,}$")
_NUM = re.compile(r"\d")


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._span = 1

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
            a = dict(attrs)
            try:
                self._span = max(1, int(a.get("colspan", 1)))
            except ValueError:
                self._span = 1
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._row.extend([""] * (self._span - 1))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def parse_table_html(html: str) -> list[list[str]]:
    p = _TableParser()
    p.feed(html)
    p.close()
    return p.rows


def parse_markdown_table(md: str) -> list[list[str]]:
    rows = []
    for line in md.splitlines():
        line = line.strip()
        if line.startswith("|") and line.endswith("|") and not re.fullmatch(r"\|[\s:\-|]+\|", line):
            rows.append([c.strip() for c in line.strip("|").split("|")])
    return rows


_OTSL = re.compile(r"<(fcel|ecel|lcel|ucel|xcel|nl)>([^<]*)")


def parse_otsl(text: str) -> list[list[str]]:
    """PaddleOCR-VL's table format (OTSL): <fcel>text <ecel> <lcel> (merged left) <ucel> <xcel> <nl>.

    Every token is a grid cell, so a row's length is its column count; merged cells become empty
    cells so column indexes stay aligned with the header. Literal '\\n' inside a cell becomes a space.
    """
    rows: list[list[str]] = [[]]
    for kind, val in _OTSL.findall(text):
        if kind == "nl":
            rows.append([])
        else:
            rows[-1].append(re.sub(r"\s+", " ", val.replace("\\n", " ")).strip() if kind == "fcel" else "")
    return [r for r in rows if r]


def parse_table_text(text: str) -> list[list[str]]:
    """HTML tables first, markdown pipe tables as a fallback; empty list if neither is found."""
    if "<fcel>" in text or "<ecel>" in text:
        return parse_otsl(text)
    if "<tr" in text.lower():
        return parse_table_html(text)
    return parse_markdown_table(text)


def grid_to_statement_rows(grid: list[list[str]], page: int) -> list[dict]:
    """Six-column grid -> statement rows (kind, date, description, reference, debit, credit, balance)."""
    body = [r for r in grid if any(c for c in r)]
    if body and not any(_NUM.search(c) for c in body[0]):      # header row: no digits anywhere
        body = body[1:]
    out: list[dict] = []
    for r in body:
        cells = (r + [""] * 6)[:6]
        date, desc, ref, debit, credit, bal = (c or None for c in cells)
        if ref and _REF.match(ref.replace(" ", "")):
            out.append(dict(kind="txn", label=None, date_raw=date, description=desc, reference=ref,
                            debit_raw=debit, credit_raw=credit, balance_raw=bal))
        else:
            # marker line (opening / brought forward / carried / closing): wording + a balance
            nums = [c for c in cells if c and _NUM.search(c)]
            out.append(dict(kind="marker", label=desc or next((c for c in cells if c and not _NUM.search(c)), None),
                            date_raw=None, description=None, reference=None, debit_raw=None, credit_raw=None,
                            balance_raw=bal or (nums[-1] if nums else None)))
    markers = [i for i, r in enumerate(out) if r["kind"] == "marker"]
    for i in markers:
        first = i == 0 or all(o["kind"] == "marker" for o in out[:i])
        out[i]["kind"] = ("opening" if page == 1 else "brought") if first else "carried"
    return out
