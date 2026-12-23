"""AI extraction of the free-text sections, per document and per group of sections, on
pseudonymized text with page markers. Every proposed item goes through the Verifier."""

from __future__ import annotations

import dataclasses
import logging
import re
from typing import Optional

from ..config import settings
from ..extract import Page
from ..models import Item
from ..understand import NARRATIVE_CATEGORIES, DocumentFacts
from ..understand.pseudonymize import Pseudonymizer
from .llm import LLMContextError, OllamaLLM
from .prompts import SYSTEM, schema_for, user_prompt
from .sections import AI_GROUPS
from .verify import Verifier

logger = logging.getLogger(__name__)


def _chunks(pages: list[Page], max_chars: int) -> list[tuple[str, dict[int, Optional[int]]]]:
    """Pseudonymized pages → texts of at most max_chars, each page under "=== PAGINA N ===".
    Returns (text, {marker N: page number}) per chunk."""
    blocks = []
    for i, p in enumerate(pages, 1):
        marker = p.number or i
        head = f"=== PAGINA {marker} ===" + (f" ({p.label})" if p.label.startswith("sezione") else "")
        body = p.text.strip()
        while len(body) > max_chars:                       # a very long page: split at a line break
            cut = body.rfind("\n", 0, max_chars)
            cut = cut if cut > max_chars // 2 else max_chars
            blocks.append((marker, p.number, f"{head}\n{body[:cut]}"))
            body = body[cut:].lstrip()
        blocks.append((marker, p.number, f"{head}\n{body}"))
    chunks, cur, cur_map, size = [], [], {}, 0
    for marker, number, text in blocks:
        if cur and size + len(text) > max_chars:
            chunks.append(("\n\n".join(cur), cur_map))
            cur, cur_map, size = [], {}, 0
        cur.append(text)
        cur_map[marker] = number
        size += len(text)
    if cur:
        chunks.append(("\n\n".join(cur), cur_map))
    return chunks


_MARKER = re.compile(r"^=== PAGINA .*$", re.M)
MAX_SPLITS = 3                   # a chunk is halved at most 3 times (1/8 of its size)


def _ask(llm: OllamaLLM, keys: list[str], facts: DocumentFacts, text: str, depth: int = 0) -> list[dict]:
    """One answer per piece of text. If the text does not fit the context window it is halved at a
    line break and both halves are asked; the second half starts with the page marker it is under."""
    try:
        return [llm.extract(SYSTEM, user_prompt(keys, facts.title, facts.date, text), schema_for(keys))]
    except LLMContextError:
        if depth >= MAX_SPLITS:
            raise
        cut = text.rfind("\n", 0, len(text) // 2)
        cut = cut if cut > len(text) // 4 else len(text) // 2
        first, second = text[:cut], text[cut:].lstrip("\n")
        markers = _MARKER.findall(first)
        if markers and not second.startswith("=== PAGINA"):
            second = f"{markers[-1]}\n{second}"
        return _ask(llm, keys, facts, first, depth + 1) + _ask(llm, keys, facts, second, depth + 1)


def _exam_findings(facts: DocumentFacts) -> Optional[list[str]]:
    """In an exam report (radiology, pathology, unclassified) the patient's problems are its abnormal
    findings as LexiCare lists them; None for letters, visits and laboratory reports."""
    if facts.category in NARRATIVE_CATEGORIES:
        return None
    return [x.text for x in facts.facts if x.kind == "finding"]


def extract_sections(facts: DocumentFacts, llm: OllamaLLM, pseud: Pseudonymizer,
                     verifier: Verifier) -> dict[str, list[Item]]:
    doc = facts.doc
    pdoc = dataclasses.replace(doc, pages=[Page(p.number, pseud.apply(p.text), p.ocr, p.label) for p in doc.pages])
    out: dict[str, list[Item]] = {}
    seen: set[tuple[str, str]] = set()
    findings = _exam_findings(facts)
    for text, page_map in _chunks(pdoc.pages, settings.llm_chunk_chars):
        for keys in AI_GROUPS:
            results = _ask(llm, keys, facts, text)
            for key, raw in ((k, r) for res in results for k in keys for r in (res.get(k) or [])):
                if not isinstance(raw, dict):
                    continue
                item = verifier.check(key, raw, doc, pdoc, page_map, facts.title, facts.date, exam_findings=findings,
                                      exam_report=findings is not None)
                if item is None:
                    continue
                dedup = (key, item.sources[0].quote.lower() + "|" + item.text.lower())
                if dedup in seen:
                    continue
                seen.add(dedup)
                out.setdefault(key, []).append(item)
    return out
