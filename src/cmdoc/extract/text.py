"""TXT → text. UTF-8 (with or without BOM) first, then Windows-1252, the usual Italian legacy encoding."""

from __future__ import annotations

from . import Page


def extract_txt(data: bytes) -> list[Page]:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return [Page(None, text, False, "documento")]
