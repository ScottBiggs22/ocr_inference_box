"""Image validation before anything reaches the pipeline. Pure functions, no I/O."""
from __future__ import annotations

import io

from PIL import Image

PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"


class Rejected(Exception):
    def __init__(self, reason: str, status: int = 400):
        super().__init__(reason)
        self.reason, self.status = reason, status


def validate_image(data: bytes, content_type: str, *, allowed_types, max_pixels: int, max_dim: int,
                   min_dim: int) -> tuple[int, int]:
    """Returns (width, height). Raises Rejected with a closed-vocabulary reason."""
    if not data:
        raise Rejected("empty_body")
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct not in allowed_types:
        raise Rejected("bad_content_type", 415)
    if not ((ct == "image/png" and data.startswith(PNG)) or (ct == "image/jpeg" and data.startswith(JPEG))):
        raise Rejected("bad_image")            # declared type must match the magic bytes
    Image.MAX_IMAGE_PIXELS = max_pixels        # makes Pillow raise DecompressionBombError past the cap
    try:
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size                     # header only: cheap, before any decode
            if not (min_dim <= w <= max_dim and min_dim <= h <= max_dim) or w * h > max_pixels:
                raise Rejected("bad_dimensions")
            if getattr(im, "n_frames", 1) != 1:
                raise Rejected("bad_image")    # one page per request, no animated/multi-frame input
            im.verify()                        # structural integrity (CRCs) without a full decode
    except Rejected:
        raise
    except Exception as e:  # noqa: BLE001  (DecompressionBomb*, truncated, corrupt)
        raise Rejected("bad_dimensions" if "pixels" in str(e).lower() else "bad_image") from None
    return w, h
