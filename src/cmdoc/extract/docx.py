"""DOCX → text (paragraphs and table rows in document order). DOCX has no fixed pages: citations
point to the line ("riga N"), counted in this text."""

from __future__ import annotations

import io
import zipfile

from ..config import settings
from . import DocumentError, Page


def _check_zip(data: bytes) -> None:
    """Refuse zip bombs before python-docx decompresses anything."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        total = sum(i.file_size for i in z.infolist())
        packed = sum(i.compress_size for i in z.infolist()) or 1
    if total > settings.max_docx_uncompressed or total / packed > settings.max_docx_ratio:
        raise DocumentError("DOCX rifiutato: contenuto compresso anomalo.")


def extract_docx(data: bytes) -> list[Page]:
    _check_zip(data)
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        d = docx.Document(io.BytesIO(data))
    except Exception as e:
        raise DocumentError("DOCX non leggibile.") from e
    lines: list[str] = []
    for block in d.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            lines.append(Paragraph(block, d).text)
        elif tag == "tbl":
            for row in Table(block, d).rows:
                cells = []
                for c in row.cells:
                    t = c.text.strip()
                    if t and (not cells or cells[-1] != t):     # merged cells repeat their text
                        cells.append(t)
                lines.append("  ".join(cells))
    return [Page(None, "\n".join(lines), False, "documento")]
