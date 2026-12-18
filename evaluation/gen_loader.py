"""Load the synthetic-statement generator without its Linux-only fonts.

The generator registers TTF fonts at import time from /usr/share/fonts, which
do not exist on macOS. Row generation, tampering and number formatting are
pure and seeded, so we stub font registration and import the module to reuse
that logic instead of copying it. The generator file itself is never modified.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "synthetic_statements" / "generate_statements.py"


def load_generator():
    from reportlab.pdfbase import pdfmetrics, ttfonts

    real_register, real_ttfont = pdfmetrics.registerFont, ttfonts.TTFont
    pdfmetrics.registerFont = lambda *a, **k: None
    ttfonts.TTFont = lambda *a, **k: None
    try:
        spec = importlib.util.spec_from_file_location("generate_statements", GENERATOR)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["generate_statements"] = mod
        spec.loader.exec_module(mod)
    finally:
        pdfmetrics.registerFont, ttfonts.TTFont = real_register, real_ttfont
    return mod
