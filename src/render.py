"""PDF page -> PIL image via pypdfium2 (no system dependencies)."""
from __future__ import annotations

import threading
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

DEFAULT_DPI = 200
_LOCK = threading.Lock()    # pdfium is not thread-safe


def page_count(pdf_path: str | Path) -> int:
    with _LOCK:
        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            return len(pdf)
        finally:
            pdf.close()


def render_page(pdf_path: str | Path, page_index: int, dpi: int = DEFAULT_DPI) -> Image.Image:
    """Render one page (0-based) to an RGB image at the requested DPI."""
    with _LOCK:
        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            return pdf[page_index].render(scale=dpi / 72).to_pil().convert("RGB")
        finally:
            pdf.close()
