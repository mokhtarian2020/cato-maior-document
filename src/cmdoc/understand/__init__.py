"""Rule-based understanding of one document, with LexiCare's extraction (copied in cmdoc.lexicare)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from ..extract import ExtractedDocument
from ..lexicare import grounding, imaging_references as ir, pdf_parser, rag_context
from . import doc_type
from .locate import Location, locate, locate_part
from .vitals import extract_vitals

logger = logging.getLogger(__name__)


LAB = "laboratory"
NARRATIVE_CATEGORIES = {LAB, "dimissione", "visita", "pronto_soccorso", "relazione"}


@dataclass
class Fact:
    """One rule-based fact with where it is in the document."""
    kind: str                     # lab | measure | finding | vital
    text: str
    quote: str
    location: Optional[Location]
    details: dict = field(default_factory=dict)


@dataclass
class DocumentFacts:
    doc: ExtractedDocument
    title: Optional[str]
    category: Optional[str]
    date: Optional[str]
    codice_fiscale: Optional[str]
    patient_name: Optional[str]
    facts: list[Fact]
    lexicare: dict                # LexiCare extract_metadata output (without the full text)


def _metadata(doc: ExtractedDocument) -> dict:
    """LexiCare's extraction. A PDF goes in as bytes, exactly as in LexiCare, unless some of its
    pages needed our OCR (then our richer text is given); other formats give their text."""
    if doc.format == "pdf" and not doc.ocr_pages:
        meta = pdf_parser.extract_metadata(doc.pdf_bytes)
    else:
        meta = pdf_parser.extract_metadata(b"", text=doc.text)
    if doc.header:                                       # CDA: the header states these, prefer it
        meta["report_type"] = doc.header.get("title") or meta.get("report_type")
        meta["report_date"] = doc.header.get("date") or meta.get("report_date")
        meta["codice_fiscale"] = doc.header.get("codice_fiscale") or meta.get("codice_fiscale")
        meta["patient_name"] = doc.header.get("patient_name") or meta.get("patient_name")
    text = meta.get("full_text") or doc.text
    category, title = doc_type.heading_type(text)
    if category and not doc.header.get("title") and (meta.get("report_category") != "laboratory"
                                                     or category in doc_type.STRONG):
        meta["report_type"], meta["report_category"] = title, category
        if category == "dimissione":
            meta["report_date"] = doc_type.discharge_date(text) or meta.get("report_date")
            meta["admission_period"] = doc_type.admission_period(text)
    meta["patient_name"] = (doc_type.valid_person_name(meta.get("patient_name"))
                            or doc_type.patient_name_from_text(text))
    return meta


def _blocks(text: str) -> list[str]:
    """Paragraphs, for organ sizes only: LexiCare joins lines without a final full stop, so a header
    with a date glued to the first sentence ("Data esame: 12/01/2026 … Fegato … 172 mm") held two
    numbers and the size was skipped. On the 3,120 reports of eval/parity_dump.py this finds 59 sizes
    LexiCare missed and loses none. Findings are NOT split: LexiCare's segmenter needs the whole
    document (page headers repeated on each page, where the body starts) — split, it cut one sentence
    at a page break and gained nothing."""
    return [b for b in re.split(r"\n[ \t]*\n", text) if b.strip()]


def _line_of(lines: list[str], name: str, value: str) -> str:
    """The report line of a value LexiCare added to its abnormal list without a line number."""
    name = re.sub(r"\s*\(altro valore\)$", "", name).strip().lower()
    with_value = [l for l in lines if value and re.search(rf"(?<![\d,.]){re.escape(value)}(?![\d,])", l)]
    return next((l.strip() for l in with_value if name and name in l.lower()),
                next((l.strip() for l in with_value if "*" in l), ""))


def _lab_facts(doc: ExtractedDocument, meta: dict) -> list[Fact]:
    """The laboratory's values. In a laboratory report the out-of-range mark is LexiCare's
    grounding.lab_findings, as its doctors see it: values starred by the laboratory or outside the
    printed range, starred values the parser did not extract, and the sediment description."""
    text = meta.get("full_text") or ""
    lines = text.split("\n")
    values = meta.get("laboratory_values") or {}
    flagged = grounding.lab_findings(text, values)[0] if meta.get("report_category") == LAB else []
    used: set[str] = set()
    out = []
    for name, v in values.items():
        if not isinstance(v, dict):
            continue
        n = v.get("line_number")
        line = lines[n - 1].strip() if isinstance(n, int) and 0 < n <= len(lines) else ""
        value = str(v.get("value", "")).strip()
        loc = locate(line, doc) if line else None
        if loc is None and value:
            loc = locate(f"{name}", doc)
        details = {"valore": value, "unita": str(v.get("unit") or ""), "riferimento": str(v.get("reference") or "")}
        mark = next((s for s in flagged if re.match(rf"{re.escape(name)}: {re.escape(value)}(?:\s|$)", s)), None)
        if mark:
            used.add(mark)
        if v.get("abnormal") is True or mark:
            details["fuori_riferimento"] = "sì"
        out.append(Fact("lab", f"{name}: {value} {v.get('unit') or ''}".strip(), line or f"{name} {value}", loc, details))
    for s in flagged:
        if s in used:
            continue
        name, _, rest = s.partition(": ")
        if name == "Sedimento":
            quote = next((l.strip() for l in lines if l.strip().lower().startswith("sedimento")), s)
            details = {"descrizione": rest, "fuori_riferimento": "sì"}
        else:
            value = rest.split(" ", 1)[0]
            quote = _line_of(lines, name, value) or s
            details = {"valore": value, "fuori_riferimento": "sì", "nota": "valore segnalato dal laboratorio"}
        out.append(Fact("lab", s, quote, locate(quote, doc), details))
    return out


def _measure_facts(doc: ExtractedDocument, meta: dict, text: str) -> list[Fact]:
    title = meta.get("report_type") or ""
    f = ir.facts(meta.get("codice_fiscale"), meta.get("report_date"), text)
    out = []
    measured = [m for block in _blocks(text) for m in rag_context._measured_sentences(block, title)]
    for m in measured:
        details = {"misura_mm": f"{m['mm']:g}"}
        if m.get("side"):
            details["lato"] = m["side"]
        ref = None if m.get("lesion") else ir.find(m.get("label", ""), title, m.get("context") or "", [m["mm"]])
        if ref:
            st = ir.status(ref, m["mm"], f)
            details["riferimento"] = ir.limits_text(ref, f)
            details["esito"] = {"sopra": "sopra il riferimento", "sotto": "sotto il riferimento",
                                "nel_riferimento": "nel riferimento", None: "riferimento non applicabile"}[st]
            details["fonti_riferimento"] = "; ".join(ir.sources_of(ref, f))
        size = re.search(r"\d+(?:[.,]\d+)?\s*(?:mm|cm)\b", m["sentence"], re.I)
        found = locate_part(m["sentence"], doc, must=size.group(0) if size else None, min_words=3)
        quote, loc = found if found else (m["sentence"], None)
        out.append(Fact("measure", m.get("label") or "misura", quote, loc, details))
    return out


def _finding_facts(doc: ExtractedDocument, meta: dict) -> list[Fact]:
    """The report's abnormal sentences, exactly as LexiCare lists them (api/analyze.py: rules + learned
    detector on the de-identified text without the request field). Same output on 3,116 real reports."""
    text = rag_context.prepare_report_text(meta.get("full_text") or doc.text, meta.get("patient_name"))
    out = []
    for s in grounding.ground_findings([], text)[0]:
        found = locate_part(s, doc)
        quote, loc = found if found else (s, None)
        out.append(Fact("finding", s, quote, loc))
    return out


def understand(doc: ExtractedDocument) -> DocumentFacts:
    meta = _metadata(doc)
    text = meta.get("full_text") or doc.text
    category = meta.get("report_category")
    facts: list[Fact] = []
    facts += _lab_facts(doc, meta)
    # findings and organ sizes: exam reports only. In a letter or a visit, LexiCare's finding rules would
    # list the whole history as "abnormal findings"; the AI sections cover those documents.
    if category not in NARRATIVE_CATEGORIES:
        facts += _measure_facts(doc, meta, text)
        facts += _finding_facts(doc, meta)
    for v in extract_vitals(doc.text):
        facts.append(Fact("vital", v["name"], v["quote"], locate(v["quote"], doc),
                          {"valore": v["value"], "unita": v["unit"]}))
    lexicare = {k: v for k, v in meta.items() if k not in ("full_text",)}
    return DocumentFacts(doc, meta.get("report_type"), category, meta.get("report_date"),
                         meta.get("codice_fiscale"), meta.get("patient_name"), facts, lexicare)
