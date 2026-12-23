"""Is a new report already in the summary under another file? (PLAN §1.1)

Only identical content is ever dropped; everything else is kept and labelled. Dropping a real report
loses clinical data; showing one twice only costs the doctor a look. Evidence on LexiCare's 3,116 real
reports: EVALUATION §5.

1. Same file (SHA-256), checked in the pipeline before reading → skipped.
2. Same words in the same order, ignoring layout, format, print stamps and page numbers → skipped.
   Re-saved PDFs, DOCX copies and re-typeset copies with a print stamp: 899 of 900 caught.
3. CDA identity (a CDA file, or the CDA embedded in a PDF: 2,084 of 3,116 real reports):
   - same setId, other version → both kept; the lower version is marked replaced by the higher one,
     whichever arrives first;
   - same setId and version but other words → kept with a warning. The one real pair of this kind
     was 0.98 similar, yet LexiCare found 5 facts in one and 6 in the other: it is not a copy;
   - relatedDocument RPLC naming another series → kept with a warning, never marked replaced:
     78 of the 89 real links join a report of another date or another exam.
4. Similar words on the same exam date → kept with a warning. Text similarity never drops anything:
   two different reports of one patient with the same date and exam title reach 0.97 (for example
   right and left side), while versions of one report go as low as 0.34. Reports that both carry
   a CDA identity with different setIds are different reports: no warning.
"""

from __future__ import annotations

import base64
import hashlib
import random
import re
from dataclasses import dataclass
from typing import Optional

from ..extract import ExtractedDocument
from ..models import DocumentIdentity, DocumentInfo

# lines that change when the same report is printed or exported again
_VOLATILE = re.compile(
    r"(?i)stampat[oa]\s+(?:il|in\s+data)|data\s+(?:di\s+)?stampa|ristampa|copia\s+conforme|"
    r"\bpag(?:ina|\.)?\s*\d+\s*(?:di|/)\s*\d+|^\s*pag(?:ina|\.)?\s*\d+\s*$|firmat[oa]\s+digitalmente")
MIN_WORDS = 20                    # shorter texts never count as "the same text"
SHINGLE = 3
PERMUTATIONS = 128
SIMILAR = 0.80                    # same date, any title
SIMILAR_SAME_TITLE = 0.60         # same date, same exam title (a scan of a report read with OCR: median 0.76)

_P = (1 << 61) - 1
_rng = random.Random(20261218)    # fixed: fingerprints must compare across rounds and releases ("mh1")
_PERMS = [(_rng.randrange(1, _P), _rng.randrange(0, _P)) for _ in range(PERMUTATIONS)]


def _words(doc: ExtractedDocument) -> list[str]:
    lines = (line for p in doc.pages for line in p.text.splitlines())
    return [w for line in lines if not _VOLATILE.search(line) for w in re.findall(r"\w+", line.lower())]


def _fingerprint(words: list[str]) -> Optional[str]:
    grams = {" ".join(words[i:i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}
    if not grams:
        return None
    hs = [int.from_bytes(hashlib.blake2b(g.encode(), digest_size=8).digest(), "big") for g in grams]
    mins = [min((a * h + b) % _P for h in hs) & 0xFFFFFFFF for a, b in _PERMS]
    return "mh1:" + base64.b64encode(b"".join(m.to_bytes(4, "big") for m in mins)).decode()


def similarity(a: Optional[str], b: Optional[str]) -> Optional[float]:
    """Estimated Jaccard similarity of the two texts' word 3-grams (± 0.03 near 0.9)."""
    if not a or not b or not a.startswith("mh1:") or not b.startswith("mh1:"):
        return None
    x, y = base64.b64decode(a[4:]), base64.b64decode(b[4:])
    if len(x) != len(y) or not x:
        return None
    return sum(x[i:i + 4] == y[i:i + 4] for i in range(0, len(x), 4)) / (len(x) // 4)


def document_identity(doc: ExtractedDocument) -> DocumentIdentity:
    words = _words(doc)
    return DocumentIdentity(
        text_hash=hashlib.sha256(" ".join(words).encode()).hexdigest() if len(words) >= MIN_WORDS else None,
        fingerprint=_fingerprint(words), **doc.identity)


@dataclass
class Match:
    action: str                   # skip_text | replaces | older | same_version | declares_replace | similar | new
    other: Optional[int] = None   # index in the list of known documents
    similarity: Optional[float] = None


def compare(new: DocumentInfo, known: list[DocumentInfo]) -> Match:
    ni = new.identity
    if ni is None:
        return Match("new")
    for k, d in enumerate(known):
        if d.identity and ni.text_hash and d.identity.text_hash == ni.text_hash:
            return Match("skip_text", k, 1.0)
    if ni.cda_set:
        # compared with the newest known version of the same report
        series = [(k, d) for k, d in enumerate(known) if d.identity and d.identity.cda_set == ni.cda_set]
        if series:
            k, d = max(series, key=lambda kd: kd[1].identity.cda_version or 0)
            sim = similarity(ni.fingerprint, d.identity.fingerprint)
            nv, kv = ni.cda_version or 0, d.identity.cda_version or 0
            if nv == kv:
                return Match("same_version", k, sim)
            return Match("replaces" if nv > kv else "older", k, sim)
        parents = [(k, d) for k, d in enumerate(known)
                   if d.identity and d.identity.cda_set and d.identity.cda_set in ni.cda_replaces and not d.replaced_by]
        if parents:
            k, d = parents[-1]
            return Match("declares_replace", k, similarity(ni.fingerprint, d.identity.fingerprint))
    best: Optional[Match] = None
    for k, d in enumerate(known):
        ki = d.identity
        if not ki or (ni.cda_set and ki.cda_set) or not new.date or d.date != new.date:
            continue
        sim = similarity(ni.fingerprint, ki.fingerprint)
        if sim is None:
            continue
        same_title = (new.title or "").strip().lower() == (d.title or "").strip().lower() != ""
        if (sim >= SIMILAR or (same_title and sim >= SIMILAR_SAME_TITLE)) and (best is None or sim > best.similarity):
            best = Match("similar", k, sim)
    return best or Match("new")
