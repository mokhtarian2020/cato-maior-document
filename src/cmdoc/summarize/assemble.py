"""Facts and verified AI items of all documents → the Patient Summary sections (PLAN §3 rules).

- No mention is not a "no": an empty section says "Non riportato nei documenti forniti";
  allergies say "non note" (Mediatec rule). "Assente" only from a cited negation.
- The same item in several documents is one item with all its sources.
- Newest first; items without a date after, in document order. Disagreements stay visible.
- Update (PLAN §1.1): the items of the previous summary stay exactly as received; a new item that
  says the same thing only adds its source to the old one; anything else is added and marked new.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from ..models import NOT_REPORTED, DocumentInfo, Item, Section, Source
from ..understand import DocumentFacts, Fact
from ..understand.identity import document_identity
from ..understand.locate import normalize
from .sections import SECTIONS

RECORD_NOTE = "Dato della cartella clinica: non ricavabile dai documenti."
ALLERGY_NOTE = "Allergie non note: non riportate nei documenti forniti."
MAX_VITALS_PER_PARAMETER = 5
MAX_LAB_VALUES_PER_TEST = 5          # same rule as the vital signs, so updates stay short over the years


def _date_key(d: Optional[str]) -> Optional[datetime]:
    if not d:
        return None
    m = re.search(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", d)
    if not m:
        return None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    year += 2000 if year < 50 else 1900 if year < 100 else 0
    try:
        return datetime(year, month, day)
    except ValueError:
        return None


def _source(f: DocumentFacts, fact: Fact) -> Source:
    loc = fact.location
    return Source(document_id=f.doc.document_id, document_title=f.title, document_date=f.date,
                  page=loc.page if loc else None, locator=loc.locator if loc else "posizione non individuata",
                  quote=fact.quote)


def _rule_items(all_facts: list[DocumentFacts]) -> dict[str, list[Item]]:
    out: dict[str, list[Item]] = {"indagini": [], "parametri_vitali": [], "visite_ricoveri": []}
    for f in all_facts:
        out["visite_ricoveri"].append(Item(
            text=f.title or "Documento senza titolo riconosciuto", date=f.date, origin="regole",
            details={"categoria": f.category or "non classificato"},
            sources=[Source(document_id=f.doc.document_id, document_title=f.title, document_date=f.date,
                            page=f.doc.pages[0].number, locator="intestazione", quote=f.title or "")]))
        labs = [x for x in f.facts if x.kind == "lab"]
        labs.sort(key=lambda x: x.details.get("fuori_riferimento") != "sì")       # out of range first
        for x in labs:
            out["indagini"].append(Item(text=x.text, date=f.date,
                                        details={"esame": f.title or "", "analita": x.text.split(": ", 1)[0],
                                                 **x.details},
                                        origin="regole", sources=[_source(f, x)]))
        for x in f.facts:
            if x.kind == "finding":
                out["indagini"].append(Item(text=x.text, date=f.date, details={"esame": f.title or ""},
                                            origin="regole", sources=[_source(f, x)]))
            elif x.kind == "measure" and "riferimento" in x.details:
                d = x.details
                out["indagini"].append(Item(
                    text=f"{x.text}: {d['misura_mm']} mm — {d['esito']} ({d['riferimento']})", date=f.date,
                    details={"esame": f.title or "", **d}, origin="regole", sources=[_source(f, x)]))
            elif x.kind == "vital":
                out["parametri_vitali"].append(Item(
                    text=f"{x.text}: {x.details['valore']} {x.details['unita']}", date=f.date,
                    details={"parametro": x.text, **x.details}, origin="regole", sources=[_source(f, x)]))
    return out


def _key_text(t: str) -> str:
    return re.sub(r"[^\w]+", " ", normalize(t)).strip()


def _add_sources(into: Item, it: Item) -> None:
    have = {(s.document_id, s.locator, s.quote) for s in into.sources}
    into.sources += [s for s in it.sources if (s.document_id, s.locator, s.quote) not in have]


def _compatible(short: Item, long: Item) -> bool:
    """`short` says nothing `long` contradicts: same negation, no other date, no other dose."""
    if short.negated != long.negated or (short.date and short.date != long.date):
        return False
    a, b = short.details.get("dose"), long.details.get("dose")
    return not a or not b or _key_text(a).replace(" ", "") == _key_text(b).replace(" ", "")


def _merge(items: list[Item], contained: bool = False) -> list[Item]:
    """One item per (text, negation, date), with the sources of all its copies. contained=True (AI
    sections): an item whose words are all in another compatible item of the section joins it
    ("penicillina" → "allergia alla penicillina (orticaria)", "Ramipril" → "Ramipril 5 mg 1 cp al mattino")."""
    merged: dict[tuple, Item] = {}
    for it in items:
        key = (_key_text(it.text), it.negated, it.date or "")
        if key in merged:
            _add_sources(merged[key], it)
        else:
            merged[key] = it.model_copy(deep=True)
    out = list(merged.values())
    if not contained:
        return out
    out.sort(key=lambda it: -len(_key_text(it.text)))                # longest first: the one that stays
    kept: list[Item] = []
    for it in out:
        t = f" {_key_text(it.text)} "
        into = next((k for k in kept if t.strip() and t in f" {_key_text(k.text)} " and _compatible(it, k)), None)
        if into is not None:
            _add_sources(into, it)
        else:
            kept.append(it)
    return kept


def _order(items: list[Item], doc_order: dict[str, int]) -> list[Item]:
    def key(it: Item):
        d = _date_key(it.date) or _date_key(it.sources[0].document_date if it.sources else None)
        return (d is None, -(d.toordinal() if d else 0), doc_order.get(it.sources[0].document_id, 99) if it.sources else 99)
    return sorted(items, key=key)


def _last_values(items: list[Item], group_of, limit: int, grouped: bool) -> tuple[list[Item], int]:
    """The newest `limit` items of each group (items are already newest first); items whose group is
    None are kept. grouped=True lists each group together (vital signs, as in the Mediatec format)."""
    groups: dict[str, list[Item]] = {}
    out: list[Item] = []
    dropped = 0
    for it in items:
        g = group_of(it)
        if g is None:
            out.append(it)
            continue
        groups.setdefault(g, [])
        if len(groups[g]) < limit:
            groups[g].append(it)
            if not grouped:
                out.append(it)
        else:
            dropped += 1
    return ([it for grp in groups.values() for it in grp] + out if grouped else out), dropped


def _vital_name(it: Item) -> str:
    return it.details.get("parametro", it.text)


def _lab_name(it: Item) -> Optional[str]:
    if "valore" not in it.details or "parametro" in it.details:
        return None                                                  # findings and sizes: all kept
    return _key_text(it.details.get("analita") or it.text.split(": ", 1)[0])


def _join_previous(old: list[Item], new: list[Item], merge: str) -> list[Item]:
    """Old items unchanged (text, details, sources: the client's version is trusted). A new item
    equal to an old one, or contained in a compatible old one (merge="contained"), adds its source
    to it; otherwise it is added with new=True. A more specific new item never replaces an old one:
    both stay visible."""
    kept = [it.model_copy(deep=True, update={"new": False}) for it in old]
    out = list(kept)
    for it in new:
        into = None
        if merge != "none":
            t = _key_text(it.text)
            into = next((k for k in kept if (_key_text(k.text), k.negated, k.date or "") ==
                         (t, it.negated, it.date or "")), None)
            if into is None and merge == "contained" and t:
                into = next((k for k in kept if f" {t} " in f" {_key_text(k.text)} " and _compatible(it, k)), None)
        if into is not None:
            _add_sources(into, it)
        else:
            out.append(it.model_copy(update={"new": True}))
    return out


def assemble(all_facts: list[DocumentFacts], ai_items: dict[str, list[Item]],
             previous: Optional[list[Section]] = None, doc_order: Optional[dict[str, int]] = None,
             warnings: Optional[list[str]] = None) -> list[Section]:
    """previous: the sections of the summary the client sent back (None on the first request).
    doc_order: document_id → position among all the summary's documents (old ones first)."""
    doc_order = doc_order or {f.doc.document_id: i for i, f in enumerate(all_facts)}
    rules = _rule_items(all_facts)
    old = {s.key: s.items for s in previous} if previous is not None else None
    dropped = 0
    sections = []
    for sd in SECTIONS:
        sec = Section(key=sd.key, title=sd.title, loinc=sd.loinc, mandatory=sd.mandatory)
        if sd.filled_by == "record":
            # never in the documents; kept if the client's system filled it
            sec.items = _join_previous(old.get(sd.key, []), [], "none") if old else []
            sec.note = None if sec.items else RECORD_NOTE
            sections.append(sec)
            continue
        items = rules.get(sd.key, []) if sd.filled_by == "rules" else ai_items.get(sd.key, [])
        merge = "none" if sd.key == "indagini" else "contained" if sd.filled_by == "ai" else "exact"
        if merge != "none":
            items = _merge(items, contained=merge == "contained")
        if old is not None:
            items = _join_previous(old.get(sd.key, []), items, merge)
        items = _order(items, doc_order)
        if sd.key == "parametri_vitali":
            items, n = _last_values(items, _vital_name, MAX_VITALS_PER_PARAMETER, grouped=True)
            dropped += n
        elif sd.key == "indagini":
            items, n = _last_values(items, _lab_name, MAX_LAB_VALUES_PER_TEST, grouped=False)
            dropped += n
        sec.items = items
        if not items:
            sec.note = ALLERGY_NOTE if sd.key == "allergie" else NOT_REPORTED
        sections.append(sec)
    if dropped and warnings is not None:
        warnings.append(f"Riportati solo gli ultimi {MAX_LAB_VALUES_PER_TEST} valori per esame di laboratorio "
                        f"e per parametro vitale: {dropped} valori più vecchi omessi.")
    return sections


def document_info(f: DocumentFacts, patient_check: str) -> DocumentInfo:
    d = f.doc
    return DocumentInfo(document_id=d.document_id, sha256=d.sha256, size_bytes=d.size, format=d.format,
                        pages=len(d.pages), ocr_pages=d.ocr_pages, title=f.title, category=f.category, date=f.date,
                        patient_check=patient_check, identity=document_identity(d))
