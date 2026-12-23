"""PDF → text per page; a page without a text layer is read with OCR (Tesseract, Italian)."""

from __future__ import annotations

import fitz  # PyMuPDF, as LexiCare (licence decision pending: PLAN §13.3)

from ..config import settings
from . import DocumentError, Page


def _ocr_page(page: "fitz.Page") -> str:
    import pytesseract
    from PIL import Image

    pix = page.get_pixmap(dpi=300)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    return pytesseract.image_to_string(img, lang=settings.ocr_lang)


def pdf_identity(data: bytes) -> dict:
    """Identity of a CDA embedded in the PDF as an attachment (67% of LexiCare's real reports carry
    one). Only the identity is read: the text still comes from the page layer, as in LexiCare."""
    from .cda import cda_identity_from_bytes

    try:
        doc = fitz.open(stream=data, filetype="pdf")
        for i in range(doc.embfile_count()):
            info = doc.embfile_info(i)
            name = (info.get("filename") or info.get("name") or "").lower()
            if not name.endswith(".xml") or int(info.get("size") or 0) > settings.max_total_bytes:
                continue
            ident = cda_identity_from_bytes(doc.embfile_get(i))
            if ident:
                return ident
    except Exception:  # a damaged attachment never fails the document
        return {}
    return {}


def extract_pdf(data: bytes) -> list[Page]:
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as e:  # corrupt or encrypted
        raise DocumentError("PDF non leggibile.") from e
    if doc.needs_pass:
        raise DocumentError("PDF protetto da password.")
    if doc.page_count > settings.max_pages:
        raise DocumentError(f"PDF di {doc.page_count} pagine: il limite è {settings.max_pages}.")
    pages = []
    for i, page in enumerate(doc):
        text = page.get_text()
        ocr = False
        if len(text.strip()) < settings.ocr_min_page_chars and page.get_images():
            ocr_text = _ocr_page(page)
            if len(ocr_text.strip()) > len(text.strip()):
                text, ocr = ocr_text, True
        pages.append(Page(i + 1, text, ocr, f"pagina {i + 1}"))
    return pages
