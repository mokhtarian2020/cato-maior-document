"""Documents → text per page, whatever the format (SRS §4.3: PDF, DOCX, TXT, CDA2 XML, JPEG/PNG).

The real type comes from the file's first bytes, never from its name or declared content type.
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Optional

from ..config import settings


class DocumentError(ValueError):
    """A document that cannot be accepted or read; the message is safe to show (no content)."""


_ZERO_WIDTH = re.compile("[​‌‍﻿]")   # as LexiCare pdf_parser: they stand for spaces


@dataclass
class Page:
    number: Optional[int]        # 1-based page; None for formats without pages (DOCX, TXT)
    text: str
    ocr: bool = False
    label: str = ""              # "pagina 1", "sezione «Anamnesi»", "documento"


@dataclass
class ExtractedDocument:
    document_id: str
    format: str                  # pdf | docx | txt | cda | jpeg | png
    sha256: str
    size: int
    pages: list[Page]
    pdf_bytes: Optional[bytes] = None            # PDFs go to LexiCare's extractor unchanged
    header: dict = field(default_factory=dict)   # CDA header: title, date, codice_fiscale, patient_name
    identity: dict = field(default_factory=dict) # CDA identity (cda_set, cda_version, cda_replaces), hashed

    @property
    def text(self) -> str:
        """Whole text. PDF pages are joined like LexiCare ("".join(page.get_text())), others by newline."""
        sep = "" if self.format == "pdf" else "\n"
        return sep.join(p.text for p in self.pages)

    @property
    def ocr_pages(self) -> list[int]:
        return [p.number or 1 for p in self.pages if p.ocr]


def detect_format(data: bytes) -> str:
    head = data[:16]
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" in z.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            pass
        raise DocumentError("Archivio ZIP non riconosciuto come DOCX.")
    sniff = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    if sniff.startswith(b"<"):
        if b"ClinicalDocument" in data[:4096]:
            return "cda"
        raise DocumentError("File XML che non è un documento CDA2 (ClinicalDocument).")
    if _looks_like_text(data):
        return "txt"
    raise DocumentError("Formato non ammesso: sono accettati PDF, DOCX, TXT, XML CDA2, JPEG, PNG.")


def _looks_like_text(data: bytes) -> bool:
    sample = data[:8192]
    if b"\x00" in sample:
        return False
    for enc in ("utf-8", "cp1252"):
        try:
            s = sample.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return False
    printable = sum(ch.isprintable() or ch in "\r\n\t" for ch in s)
    return printable / max(len(s), 1) > 0.95


def check_request_limits(files: list[tuple[str, bytes]]) -> None:
    """SRS LX-FR-02: 1 to 3 documents, at most 10 MB in total; refused with the reason."""
    if not 1 <= len(files) <= settings.max_documents:
        raise DocumentError(f"Una richiesta contiene da 1 a {settings.max_documents} documenti (ricevuti {len(files)}).")
    total = sum(len(b) for _, b in files)
    if total > settings.max_total_bytes:
        raise DocumentError(f"Dimensione totale {total / 1048576:.1f} MB oltre il limite di "
                            f"{settings.max_total_bytes // 1048576} MB.")
    for name, b in files:
        if not b:
            raise DocumentError("Documento vuoto.")


def extract(data: bytes, document_id: Optional[str] = None) -> ExtractedDocument:
    """Bytes of one document → its text per page. Raises DocumentError with a safe message."""
    fmt = detect_format(data)
    doc_id = document_id or uuid.uuid4().hex[:12]
    sha = hashlib.sha256(data).hexdigest()
    header: dict = {}
    pdf_bytes = None
    identity: dict = {}
    if fmt == "pdf":
        from .pdf import extract_pdf, pdf_identity
        pages = extract_pdf(data)
        pdf_bytes = data
        identity = pdf_identity(data)
    elif fmt == "docx":
        from .docx import extract_docx
        pages = extract_docx(data)
    elif fmt == "txt":
        from .text import extract_txt
        pages = extract_txt(data)
    elif fmt == "cda":
        from .cda import extract_cda
        pages, header = extract_cda(data)
        identity = header.pop("identity", {})
    else:
        from .image import extract_image
        pages = extract_image(data)
    for p in pages:
        p.text = _ZERO_WIDTH.sub(" ", p.text)
    if not any(p.text.strip() for p in pages):
        raise DocumentError("Nessun testo leggibile nel documento.")
    return ExtractedDocument(doc_id, fmt, sha, len(data), pages, pdf_bytes, header, identity)
