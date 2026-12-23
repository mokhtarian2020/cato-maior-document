"""Find a quote in a document's pages, tolerant only of what text extraction changes
(line breaks, spacing, typographic quotes and dashes, soft hyphens, case). Anything else is not
the same text, and the quote is not found."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from ..extract import ExtractedDocument

_TRANS = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'", "“": '"', "”": '"', "«": '"', "»": '"',
                        "–": "-", "—": "-", "­": None, " ": " "})


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Lower-cased text, every whitespace run one space; map[i] = index of that character in `text`."""
    out: list[str] = []
    mp: list[int] = []
    for i, ch in enumerate(text):
        t = ch.translate(_TRANS)
        if not t:
            continue                                   # soft hyphen
        if t.isspace():
            if out and out[-1] != " ":
                out.append(" ")
                mp.append(i)
            continue
        for c in t.lower():
            out.append(c)
            mp.append(i)
    if out and out[-1] == " ":
        out.pop()
        mp.pop()
    return "".join(out), mp


def normalize(text: str) -> str:
    return normalize_with_map(text)[0]


_HYPHEN_BREAK = re.compile(r"(\w)- (\w)")


@dataclass
class Location:
    page_index: int
    page: Optional[int]
    line: int
    locator: str


def _locator(doc: ExtractedDocument, page_index: int, line: int) -> str:
    page = doc.pages[page_index]
    if doc.format in ("docx", "txt"):
        return f"riga {line}"
    return page.label or f"pagina {page.number}"


def locate(quote: str, doc: ExtractedDocument, prefer_page: Optional[int] = None) -> Optional[Location]:
    """Where `quote` is in `doc`, or None. The preferred page (the one cited) is searched first."""
    nq = normalize(quote)
    if len(nq) < 3:
        return None
    order = sorted(range(len(doc.pages)), key=lambda i: doc.pages[i].number != prefer_page)
    for i in order:
        text = doc.pages[i].text
        ns, mp = normalize_with_map(text)
        at = ns.find(nq)
        if at >= 0:
            return Location(i, doc.pages[i].number, text.count("\n", 0, mp[at]) + 1, _locator(doc, i, text.count("\n", 0, mp[at]) + 1))
        joined = _HYPHEN_BREAK.sub(r"\1\2", ns)       # a word split at a line end: "epati- co"
        if joined != ns and _HYPHEN_BREAK.sub(r"\1\2", nq) in joined:
            return Location(i, doc.pages[i].number, 1, _locator(doc, i, 1))
    return None


def locate_part(sentence: str, doc: ExtractedDocument, must: Optional[str] = None,
                min_words: int = 4) -> Optional[tuple[str, Location]]:
    """(quote, location) for a rule fact: the whole sentence if the document has it verbatim, else its
    longest run of words that the document has (containing `must`, e.g. the measured size). LexiCare
    joins lines across a removed header or a page break ("ECOGRAFIA … Referto Tiroide in sede …"), so
    its sentence is not always the document's own text, and a quote must be. None: nothing found."""
    loc = locate(sentence, doc)
    if loc is not None:
        return sentence, loc
    words = sentence.split()
    pages = [normalize(p.text) for p in doc.pages]
    need = normalize(must) if must else None
    for size in range(len(words) - 1, min_words - 1, -1):
        for start in range(len(words) - size + 1):
            part = " ".join(words[start:start + size])
            np_ = normalize(part)
            if (need and need not in np_) or not any(np_ in p for p in pages):
                continue
            loc = locate(part, doc)
            if loc is not None:
                return part, loc
    return None
