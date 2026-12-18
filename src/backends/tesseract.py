"""Tesseract baseline (``eng`` only): the floor the harness is proven against.

Deliberately simple and *tuned to the synthetic layout* (fixed column offsets,
a statement reference pattern). It is a baseline for the harness, not a
general table parser. It does not read the page header (header fields stay
empty), which the report shows as zero header recall.
"""
from __future__ import annotations

import csv
import io
import re
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image

from src.backends.base import Block, PageMeta, ParsedPage, rows_to_html

_REF = re.compile(r"^[A-Z]{2}\d{9,}$")
_NUM = re.compile(r"^[\-\(]?[\d][\d.,'’  ]*[\)\-]?$")
_DATE_TOK = re.compile(r"^(\d[\d/.\-]*|[A-Z][a-z]{2})$")
MM = 25.4


class TesseractBackend:
    name = "tesseract"

    def __init__(self, lang: str = "eng", psm: int = 6):
        self.lang, self.psm = lang, psm

    def version(self) -> str:
        out = subprocess.run(["tesseract", "--version"], capture_output=True, text=True)
        return (out.stdout or out.stderr).splitlines()[0]

    def _tsv(self, image: Image.Image) -> list[dict]:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "page.png"
            image.save(p)
            r = subprocess.run(["tesseract", str(p), "stdout", "-l", self.lang, "--psm", str(self.psm), "tsv"],
                               capture_output=True, text=True, check=True)
        rows = list(csv.DictReader(io.StringIO(r.stdout), delimiter="\t", quoting=csv.QUOTE_NONE))
        return [w for w in rows if w.get("text", "").strip() and int(w["level"]) == 5]

    def parse_page(self, image: Image.Image, page_meta: PageMeta) -> ParsedPage:
        t0 = time.time()
        try:
            words = self._tsv(image)
        except Exception as e:  # noqa: BLE001 - recorded, never dropped
            return ParsedPage(page_meta.page, [], {}, time.time() - t0, error=f"tesseract failed: {e}")
        lines: dict[tuple, list[dict]] = {}
        for w in words:
            lines.setdefault((w["block_num"], w["par_num"], w["line_num"]), []).append(w)
        px_mm = page_meta.dpi / MM
        ordered = sorted(lines.values(), key=lambda ws: min(int(w["top"]) for w in ws))
        parsed = []
        for ws in ordered:
            ws.sort(key=lambda w: int(w["left"]))
            toks = [w["text"] for w in ws]
            ref_i = next((i for i, t in enumerate(toks) if _REF.match(t)), None)
            parsed.append((ws, toks, ref_i))
        txn_idx = [i for i, (_, _, r) in enumerate(parsed) if r is not None]
        rows: list[dict] = []
        for i in txn_idx:
            ws, toks, ref_i = parsed[i]
            d = 0
            while d < ref_i and _DATE_TOK.match(toks[d]) and d < 3:
                d += 1
            date = " ".join(toks[:d])
            desc = " ".join(toks[d:ref_i])
            tail = ws[ref_i + 1:]
            nums = [w for w in tail if _NUM.match(w["text"])]
            debit = credit = bal = None
            if nums:
                bal_w = nums[-1]
                bal = bal_w["text"]
                bal_right = int(bal_w["left"]) + int(bal_w["width"])
                if len(nums) >= 2:
                    a = nums[-2]
                    dist = (bal_right - (int(a["left"]) + int(a["width"]))) / px_mm
                    if dist < 38:       # credit column sits ~25 mm left of balance, debit ~51 mm
                        credit = a["text"]
                    else:
                        debit = a["text"]
            rows.append(dict(kind="txn", label=None, date_raw=date, description=desc, reference=toks[ref_i],
                             debit_raw=debit, credit_raw=credit, balance_raw=bal))
        # marker rows: the numeric line just before the first txn and just after the last
        def marker(idx, kind):
            if idx < 0 or idx >= len(parsed):
                return None
            ws, toks, ref_i = parsed[idx]
            if ref_i is not None or not toks or not _NUM.match(toks[-1]):
                return None
            return dict(kind=kind, label=" ".join(toks[:-1]), date_raw=None, description=None, reference=None,
                        debit_raw=None, credit_raw=None, balance_raw=toks[-1])
        if txn_idx:
            first = marker(txn_idx[0] - 1, "opening" if page_meta.page == 1 else "brought")
            last = marker(txn_idx[-1] + 1, "carried")
            rows = ([first] if first else []) + rows + ([last] if last else [])
        blocks = [Block("table", 0, None, None, rows_to_html(rows), rows)] if rows else []
        return ParsedPage(page_meta.page, blocks, {"n_words": len(words)}, time.time() - t0, header={})
