"""JPEG/PNG (a photographed or scanned report) → text with OCR.

The EXIF orientation is applied first: phones store rotation there, and a sideways page reads as noise.
"""

from __future__ import annotations

import io

from ..config import settings
from . import DocumentError, Page


def extract_image(data: bytes) -> list[Page]:
    import pytesseract
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = settings.max_image_pixels     # decompression-bomb guard
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Image.DecompressionBombError as e:
        raise DocumentError("Immagine oltre il limite di pixel.") from e
    except Exception as e:
        raise DocumentError("Immagine non leggibile.") from e
    img = ImageOps.exif_transpose(img).convert("L")
    if img.width < 1600:                                   # small photos: OCR reads better at ~300 dpi size
        f = 1600 / img.width
        img = img.resize((1600, int(img.height * f)), Image.LANCZOS)
    text = pytesseract.image_to_string(img, lang=settings.ocr_lang)
    return [Page(1, text, True, "immagine")]
