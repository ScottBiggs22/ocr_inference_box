from src.backends.table_rows import grid_to_statement_rows, parse_table_html, parse_table_text

HTML = """<table><tr><th>Date</th><th>Description</th><th>Reference</th><th>Debit</th><th>Credit</th><th>Balance</th></tr>
<tr><td></td><td>Balance brought forward</td><td></td><td></td><td></td><td>10,877.24</td></tr>
<tr><td>13 Jan 2026</td><td>DIRECT DEBIT AQUAFLOW WA</td><td>SG26011385423</td><td>168.16</td><td></td><td>10,709.08</td></tr>
<tr><td>27 Jan 2026</td><td>SALARY ORBITAL DYNAMICS L</td><td>SG26012734165</td><td></td><td>6,993.87</td><td>16,957.72</td></tr>
<tr><td></td><td>Balance carried forward</td><td></td><td></td><td></td><td>16,957.72</td></tr></table>"""


def test_html_to_rows_page2():
    rows = grid_to_statement_rows(parse_table_html(HTML), page=2)
    assert [r["kind"] for r in rows] == ["brought", "txn", "txn", "carried"]
    assert rows[0]["balance_raw"] == "10,877.24" and rows[0]["label"] == "Balance brought forward"
    assert rows[1]["debit_raw"] == "168.16" and rows[1]["credit_raw"] is None
    assert rows[2]["credit_raw"] == "6,993.87" and rows[2]["reference"] == "SG26012734165"


def test_first_page_marker_is_opening():
    rows = grid_to_statement_rows(parse_table_html(HTML), page=1)
    assert rows[0]["kind"] == "opening"


def test_colspan_keeps_column_index():
    html = "<table><tr><td colspan='2'>13 Jan 2026 DESC</td><td>SG26011385423</td><td>1.00</td><td></td><td>9.00</td></tr></table>"
    rows = grid_to_statement_rows(parse_table_html(html), page=2)
    assert rows[0]["reference"] == "SG26011385423" and rows[0]["debit_raw"] == "1.00" and rows[0]["balance_raw"] == "9.00"


def test_markdown_fallback_and_empty():
    md = "| Date | Desc | Ref | Debit | Credit | Bal |\n|---|---|---|---|---|---|\n| 01/01/2026 | RENT | GB26010112345 | 5.00 | | 95.00 |"
    rows = grid_to_statement_rows(parse_table_text(md), page=2)
    assert rows[0]["kind"] == "txn" and rows[0]["balance_raw"] == "95.00"
    assert parse_table_text("no table here") == []


def test_otsl_parsing_and_row_mapping():
    from src.backends.table_rows import parse_otsl
    otsl = ("<fcel>Date<fcel>Description<fcel>Reference<fcel>Debit<fcel>Credit<fcel>Balance<nl>"
            "<ecel><fcel>Balance brought forward<ecel><ecel><ecel><fcel>10,877.24<nl>"
            "<fcel>13 Jan 2026<fcel>DIRECT DEBIT\\nAQUAFLOW<fcel>SG26011385423<fcel>168.16<ecel><fcel>10,709.08<nl>")
    grid = parse_otsl(otsl)
    assert all(len(r) == 6 for r in grid)
    assert grid[2][1] == "DIRECT DEBIT AQUAFLOW"
    rows = grid_to_statement_rows(parse_table_text(otsl), page=2)
    assert [r["kind"] for r in rows] == ["brought", "txn"] and rows[1]["debit_raw"] == "168.16"
