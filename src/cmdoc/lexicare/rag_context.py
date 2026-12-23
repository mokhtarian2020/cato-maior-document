# backend/core/rag_context.py
"""
Patient-history context for the diagnosis prompt, pipeline v2 (RAG_PIPELINE=v2).

Why v2 (measured on the project's reports, rag_evaluation/ and chapter 8 of the
RAG evaluation report):
  * 67 % of the chunks v1 handed to MedGemma were PDF headers, addresses and
    signatures, because the radiology query is the first 1,500 characters of the
    report — mostly header. → strip administrative text before indexing and
    from the query (strip_admin).
  * v1's fallback search always injected history, even of another body region
    (negative rejection 0.80). → only earlier reports of the same exam or of an
    overlapping anatomical region are ever shown (is_relevant).
  * The three chunks usually came from one report (1.18 distinct reports).
    → one block per earlier report, up to three reports (select_reports, block).
  * MedGemma described a measured change correctly in 6 of 60 planted cases.
    → the change of an unambiguously matched measurement is computed here and
    given to the model as a line, never guessed (measurement_trends, lab_trends).

Everything here is a pure function of text and dicts, so the evaluation harness
runs exactly this code. Database access stays in rag_engine / api.analyze.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Iterable, Optional

from . import clinical_values  # cmdoc: was a core/backend.core import shim


def pipeline() -> str:
    """'v2' (this module, default since it passed its evaluation on 2026-10-16:
    rag_evaluation/results/*_v2.json) or 'v1' (original, kept for rollback).
    Read at call time so tests and the evaluation can switch it."""
    return (os.getenv("RAG_PIPELINE") or "v2").strip().lower()


MAX_REPORTS = 3
MAX_BLOCK_CHARS = 1200

# ──────────────────────────────────────────────
# 1. Administrative text
# ──────────────────────────────────────────────
# A line is cut at its first administrative marker: findings often share a PDF
# line with the signature ("Ombra cardiaca nei limiti. FIRMATO DA ..."), so the
# text before the marker is kept. All-capitals lines are header lines (patient
# name, exam titles). Checked by hand on 120 chunks (38/40 on an unseen sample).
ADMIN_MARKER = re.compile(
    r"[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]|codice fiscale|\bc\.f\.|sesso:|comune (?:nascita|residenza)|"
    r"asl residenza|data di nascita|indirizzo\s*:|residenza\s*:|partita iva|\bsig\.(?:ra)?\s|\S+@\S+|"
    r"richiest[ae]\b|richiedente|accett?azion|accettato|refertato|data stampa|pagina \d|pag\.\s*\d|"
    r"referto n\.|direttore|presidio ospedaliero|esami eseguiti|ios spa|\bvia (?:felice|mauro)|pomigliano|"
    r"\btel[.:]|\bcod\.|\d{5} - |firmat[oa]|validato|medico radiologo|\bdr\.|\bdott\.|"
    r"classe (?:di )?dose|d\.lgs|nosologico|d\.nasc|sanitario responsabile|quesito diagnostico|"
    r"prestazioni|\[\d{4,}\]|\butc\b", re.I)


def _strip_line(line: str) -> str:
    if line.upper() == line:
        return ""
    m = ADMIN_MARKER.search(line)
    return (line[:m.start()] if m else line).strip()


def strip_admin(text: str) -> str:
    """The report without header, address, identifier and signature text."""
    return "\n".join(x for x in (_strip_line(l) for l in (text or "").split("\n")) if x)


def has_clinical_content(text: str, min_letters: int = 15) -> bool:
    """True if the text still carries clinical prose once administrative text is cut
    (>= 15 letters in lower-case words; names and titles are capitalised)."""
    return sum(len(w) for w in re.findall(r"\b[a-zà-ÿ]+", strip_admin(text))) >= min_letters


# ──────────────────────────────────────────────
# 2. What MedGemma reads of the CURRENT report
# ──────────────────────────────────────────────
CF_RE = re.compile(r"\b[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]\b", re.I)


def deidentify(text: str, patient_name: Optional[str] = None) -> str:
    """Remove the codice fiscale and the patient's full name (either order).
    Single name words are left alone: 'Felice' is also a street, 'Rosa' a colour."""
    out = CF_RE.sub("[CF]", text or "")
    words = [w for w in re.split(r"\s+", (patient_name or "").strip()) if len(w) >= 2]
    if len(words) >= 2:
        for seq in (words, list(reversed(words))):
            out = re.sub(r"\b" + r"\s+".join(re.escape(w) for w in seq) + r"\b", "[paziente]", out, flags=re.I)
    return out


# The value may follow on the next line ("Quesito diagnostico:\nVARICOCELE\nPrestazioni ..."):
# remove up to "Prestazioni" when it follows within 200 characters, else the value line.
REQUEST_FIELD = re.compile(r"quesito\s+diagnostico\s*:\s*(?:.{0,200}?(?=\bprestazioni\b)|[^\n]*)", re.I | re.S)


def remove_request_field(text: str) -> str:
    """Drop the request reason ('Quesito diagnostico: ...'): it is why the exam was
    ordered, not a finding. Labelling it did not help — 17-18 % of diagnoses repeated
    it as a finding in v1 and in v2 with the label (rag_evaluation, 161 reports)."""
    return REQUEST_FIELD.sub("", text or "")


def prepare_report_text(text: str, patient_name: Optional[str] = None) -> str:
    """What MedGemma reads of the current report (v2): no identifiers, no request field."""
    return remove_request_field(deidentify(text, patient_name))


_NOT_REPORTED = re.compile(r"\b(non\s+esegu\w*|ved[ie]?\s+altr\w*|saltro)\b", re.I)


def is_empty_report(text: str) -> bool:
    """True when the report body holds no finding: nothing but headers, or only a note
    that it was not done / is elsewhere ('non eseguito', 'vedi altro'). A short real
    finding ('Assente 28. Carie coronale di 25.') is NOT empty."""
    body = strip_admin(text)
    letters = sum(len(w) for w in re.findall(r"\b[a-zà-ÿ]+", body))
    return letters == 0 or (letters < 15 and bool(_NOT_REPORTED.search(body)))


def empty_report_result() -> dict:
    """AI result for an empty report: no model call (MedGemma invented whole exams for
    them). Flagged as not analysed — never as 'no anomalies'."""
    return {"anomalie": [], "esami_consigliati": [], "gravita": "non disponibile", "structured_values": {},
            "errore": "referto_senza_contenuto",
            "messaggio": "Referto senza contenuto clinico (es. «non eseguito», «vedi altro»): nessuna analisi AI eseguita"}


# ──────────────────────────────────────────────
# 3. Relevance: same exam, or overlapping anatomical region
# ──────────────────────────────────────────────
# (part, regex on the lower-cased exam title). Laterality applies to limbs only.
_LIMBS = {"spalla", "omero", "gomito", "avambraccio", "polso", "mano", "anca", "femore", "ginocchio",
          "gamba", "caviglia", "piede"}
_PARTS = [
    ("torace", r"\b(torac|polmon|emitorace)"),
    ("addome", r"\b(addom|fegat|epatic|colecist|pancrea|milz|renal|reni\b)"),
    ("pelvi_organi", r"\b(eco(?:grafia)?\s+(?:del\s+)?bacino|pelvic|utero|ovai|annessi|prostat|vescic|transvagin)"),
    ("scroto", r"\b(testicol|scrot)"),
    ("mammella", r"\b(mamm|senolog)"),
    ("collo", r"\b(tiroid|collo\b|salivar|parotid)"),
    ("cranio_facciale", r"\b(massiccio facciale|seni paran|teleradiograf|\batm\b)"),
    ("encefalo", r"\b(encefal|cerebr|tc cranio|tac cranio|rm cranio|risonanza magnetica (?:del )?cranio)"),
    ("denti", r"\b(dentari|dental|ortopanoram)"),
    ("orecchio", r"\b(orecchi|rocca petrosa|mastoid)"),
    ("colonna_cervicale", r"\b(cervical|rachide cervicale|c[1-7]\b)"),
    ("colonna_dorsale", r"\b(dorsal|rachide dorsale)"),
    ("colonna_lombosacrale", r"\b(lomb|sacral)"),
    ("bacino", r"\bbacino\b"),
    ("anca", r"\b(anca|anche|cox)"),
    ("femore", r"\bfemor"),
    ("ginocchio", r"\bginocch"),
    ("gamba", r"\b(gamba|tibia|perone)"),
    ("caviglia", r"\bcavigli"),
    ("piede", r"\bpied"),
    ("spalla", r"\bspall"),
    ("omero", r"\b(omer|braccio\b)"),
    ("gomito", r"\bgomit"),
    ("avambraccio", r"\bavambracc"),
    ("polso", r"\bpols"),
    ("mano", r"\bman[oi]\b"),
    ("urine", r"\burin"),
    ("sangue_emocromo", r"\b(emocromo|ematolog|formula leucocitaria)"),
    ("coagulazione", r"\b(coagul|inr\b|ptt?\b)"),
    ("biochimica", r"\b(chimica clinica|biochimic|ematochimic|metabolic)"),
]
_PARTS = [(name, re.compile(rx)) for name, rx in _PARTS]
_RIGHT = re.compile(r"\b(dx|destr[oa]|dex)\b")
_LEFT = re.compile(r"\b(sx|sin|sinistr[oa])\b")
_BILATERAL = re.compile(r"\b(bilateral|bilat|comparativ)")


def normalize_title(title: str) -> str:
    return re.sub(r"\s+", " ", (title or "").strip().lower())


def body_regions(title: str) -> set[tuple[str, Optional[str]]]:
    """Anatomical regions an exam title examines, with side for limbs (None = not
    stated). Empty set = region not determinable from the title."""
    t = normalize_title(title)
    parts = {name for name, rx in _PARTS if rx.search(t)}
    if re.search(r"\beco", t) and "bacino" in parts:          # pelvic ultrasound = organs, not bone
        parts.discard("bacino")
        parts.add("pelvi_organi")
    if re.search(r"\b(colonna|rachide)\b", t) and not parts & {"colonna_cervicale", "colonna_dorsale", "colonna_lombosacrale"}:
        parts |= {"colonna_cervicale", "colonna_dorsale", "colonna_lombosacrale"}
    if re.search(r"\barti inferiori\b", t):
        parts |= {"femore", "ginocchio", "gamba"}
    if parts & {"bacino"}:
        parts.add("anca")
    if "anca" in parts:
        parts.add("bacino")
    if _BILATERAL.search(t) or (_RIGHT.search(t) and _LEFT.search(t)) or re.search(r"\barti inferiori\b", t):
        sides: tuple = ("dx", "sx")
    elif _RIGHT.search(t):
        sides = ("dx",)
    elif _LEFT.search(t):
        sides = ("sx",)
    else:
        sides = (None,)
    return {(p, s) for p in parts for s in (sides if p in _LIMBS else (None,))}


_UNNAMED_TITLES = {"", "sconosciuto", "referto non classificato", "visita specialistica"}


def is_relevant(current_title: str, earlier_title: str) -> bool:
    """An earlier report belongs in the context only if it is the same exam or
    examines an overlapping region (for limbs, the same side or an unstated one). A title that does not
    name the exam ("Referto non classificato", "sconosciuto", "Visita specialistica") matches nothing."""
    if {normalize_title(current_title), normalize_title(earlier_title)} & _UNNAMED_TITLES:
        return False
    if normalize_title(current_title) == normalize_title(earlier_title):
        return True
    a, b = body_regions(current_title), body_regions(earlier_title)
    return any(pa == pb and (sa is None or sb is None or sa == sb) for pa, sa in a for pb, sb in b)


# ──────────────────────────────────────────────
# 4. Selecting reports and building blocks
# ──────────────────────────────────────────────

def select_reports(chunks: Iterable[dict], current_title: str, k: int = MAX_REPORTS) -> list:
    """chunks: dicts with report_key, report_type, report_date, similarity.
    Returns up to k relevant report keys: same exam first, then by best chunk
    similarity, then the more recent. Unrelated reports are never returned."""
    best: dict = {}
    for c in chunks:
        if not is_relevant(current_title, c.get("report_type") or ""):
            continue
        key = c["report_key"]
        if key not in best or c["similarity"] > best[key]["similarity"]:
            best[key] = c
    cur = normalize_title(current_title)

    def rank(c):
        date = c.get("report_date") or datetime.min
        return (normalize_title(c.get("report_type")) == cur, c["similarity"], date)
    return [c["report_key"] for c in sorted(best.values(), key=rank, reverse=True)[:k]]


def _sentences(text: str) -> list[str]:
    """Sentences, with PDF line wraps joined first: a line break is not a sentence end."""
    return [s.strip() for s in re.split(r"(?<=[.;!?])\s+", re.sub(r"\s*\n\s*", " ", text or "")) if s.strip()]


def report_text(chunks: Iterable[dict], max_chars: int = MAX_BLOCK_CHARS) -> str:
    """A report rebuilt from its chunks: chunk order, overlap removed, admin text cut,
    limited to max_chars on a sentence boundary."""
    seen, out, size = set(), [], 0
    for c in sorted(chunks, key=lambda c: c.get("chunk_index", 0)):
        for s in _sentences(strip_admin(c["text"])):
            if s in seen:
                continue
            if size + len(s) > max_chars and out:
                return " ".join(out)
            seen.add(s)
            out.append(s)
            size += len(s) + 1
    return " ".join(out)


def parse_date(value) -> Optional[datetime]:
    """'dd/mm/yyyy' (and similar) or a datetime → datetime; anything else → None."""
    if isinstance(value, datetime):
        return value
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value)[:10], fmt)
        except (TypeError, ValueError):
            pass
    return None


def _fmt_date(d) -> str:
    return d.strftime("%d/%m/%Y") if hasattr(d, "strftime") else "data sconosciuta"


def compose_context(blocks: list[dict], trends: list[str]) -> str:
    """blocks: dicts with title, date, text (already selected and ordered)."""
    parts = [f"[R{i + 1}] {b['title'] or 'Referto'} del {_fmt_date(b['date'])}\n{b['text']}"
             for i, b in enumerate(blocks) if b.get("text")]
    if not parts:
        return ""
    text = "\n\n".join(parts)
    if trends:
        text += "\n\nANDAMENTO DELLE MISURE (calcolato automaticamente dai referti):\n" + "\n".join(f"- {t}" for t in trends)
    return text


# ──────────────────────────────────────────────
# 5. Measured changes, computed — never guessed
# ──────────────────────────────────────────────
_LESION = [("cisti", r"\bcist"), ("nodulo", r"nodul"), ("formazione", r"formazion"), ("lesione", r"lesion"),
           ("linfonodo", r"linfonod"), ("angioma", r"angiom"), ("calcolo", r"calcol|litias"),
           ("massa", r"\bmass[ae]\b"), ("adenopatia", r"adenopat|linfoadeno")]
_ORGAN = [("fegato", r"fegat|epatic|\b[iv]+s\b"), ("rene", r"\bren[ei]\b|renal|cortical|mesorenal|parapielic"),
          ("tiroide", r"tiroid|\blob[oi] (?:dx|sx|destr|sinistr)"), ("mammella", r"mammel|\bq[si][ei]\b|seno\b"),
          ("polmone", r"polmon|\bl[sim][sd]\b|lingula|scissur"), ("milza", r"milz|splen"),
          ("pancreas", r"pancrea"), ("colecisti", r"colecist"), ("annesso", r"annes|ovai|ovaric"),
          ("utero", r"uter"), ("prostata", r"prostat"), ("surrene", r"surren"), ("testicolo", r"testic|epididim"),
          ("ascella", r"ascell"), ("collo", r"cervical|laterocervical|sottomandibol"), ("mediastino", r"mediastin")]
_MEASURE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d)?)\s?(mm|cm)\b", re.I)


def _side(sentence: str) -> Optional[str]:
    s = sentence.lower()
    r, l = bool(_RIGHT.search(s)), bool(_LEFT.search(s))
    return "dx" if r and not l else "sx" if l and not r else None


def _organ(text: str) -> Optional[str]:
    """The one organ a text names, or None (none or several)."""
    low = (text or "").lower()
    found = {n for n, rx in _ORGAN if re.search(rx, low)}
    return found.pop() if len(found) == 1 else None


def extract_measures(text: str, title: str = "") -> list[dict]:
    """Single-size measured findings: one size per sentence (never 'A x B'), lesion type
    identified, organ from the sentence — or, when the sentence names none, from the
    sentence just before ('Reni in sede. Cisti corticale di 35 mm.') or from an exam
    title that names a single organ ('Ecografia Tiroide')."""
    out, previous = [], None
    title_organ = _organ(title)
    for s in _sentences(strip_admin(text)):
        low = s.lower()
        organ_here = next((n for n, rx in _ORGAN if re.search(rx, low)), None)
        sizes = _MEASURE.findall(low)
        lesion = next((n for n, rx in _LESION if re.search(rx, low)), None)
        if len(sizes) == 1 and not re.search(r"\d\s?[x×]\s?\d", low) and lesion:
            organ = organ_here or _organ(previous or "") or title_organ
            if organ:
                value, unit = sizes[0]
                mm = float(value.replace(",", ".")) * (10 if unit.lower() == "cm" else 1)
                out.append({"key": (lesion, organ, _side(s)), "mm": mm, "sentence": s})
        previous = s
    return out


def _mm(v: float) -> str:
    return f"{v:g}".replace(".", ",") + " mm"


MARKED_CHANGE = 0.5        # relative change …
MARKED_CHANGE_DAYS = 90    # … within this interval → flagged for verification


# Template matching: a radiologist's follow-up usually repeats the sentence of the
# earlier report with a new size ("Cisti corticale a sin di 28 mm" → "... di 35 mm").
TEMPLATE_MIN = 0.6         # word overlap (Jaccard on stems, numbers excluded) to call two sentences the same finding
TEMPLATE_MARGIN = 0.15     # the best earlier sentence must beat the second by this much (else ambiguous)
KEY_MIN_OVERLAP = 0.4      # lesion-type/organ/side fallback: minimum word overlap as well
_TPL_STOP = {"della", "delle", "dello", "degli", "nella", "nelle", "circa", "presenza", "diametro", "dimensioni", "massimo",
             "maggiore", "valore", "referto"}


_SIDE_VALUE = re.compile(r"\b(dx|destr[oa]|sx|sn|sin|sinistr[oa])\b[^\d.;]{0,15}?(\d{1,3}(?:[.,]\d)?)\s?(mm|cm)\b")


# Organs named explicitly — not "lobo dx", which is liver, lung or thyroid depending on the exam;
# "renale" but not "sottorenale" / "surrenale" (the aorta below the kidneys, the adrenal gland)
_ORGAN_NOUN = [(n, rx) for n, rx in [("fegato", r"fegat|epatic"), ("rene", r"\bren[ei]\b|\brenal"), ("tiroide", r"tiroid"),
               ("mammella", r"mammel"), ("polmone", r"polmon"), ("milza", r"milz|splen"), ("pancreas", r"pancrea"),
               ("colecisti", r"colecist"), ("utero", r"\buter"), ("prostata", r"prostat"), ("vescica", r"vescic"),
               ("aorta", r"\baort"), ("ovaio", r"ovai|ovaric"), ("testicolo", r"testic"), ("surrene", r"surren"),
               ("vena porta", r"vena\s+porta|\bportal"), ("via biliare", r"via\s+biliare\s+principale|coledoc|\bvbp\b")]]


def _explicit_organ(text: str) -> Optional[str]:
    """The organ named last in the text (the one a measure that follows refers to)."""
    low, best = (text or "").lower(), (-1, None)
    for n, rx in _ORGAN_NOUN:
        for m in re.finditer(rx, low):
            best = max(best, (m.start(), n))
    return best[1]


def _title_organ(title: str) -> Optional[str]:
    """The one organ an exam title names ('Ecografia Tiroide'), or None (none or several:
    'Ecografia addome completo', 'Ecografia reni e vescica')."""
    low = (title or "").lower()
    found = {n for n, rx in _ORGAN_NOUN if re.search(rx, low)}
    return found.pop() if len(found) == 1 else None


_DIMENSION = [("trasverso", r"trasvers"), ("antero-posteriore", r"antero.?posterior|\bap\b"),
              ("spessore", r"spessore"), ("calibro", r"calibro|diametro\s+(?:del\s+)?lume"),
              ("longitudinale", r"longitudin|\bdl\b|bipolar|cranio.?caudal|lunghezza")]


def _dimension(text: str) -> frozenset:
    """Which dimension a sentence measures (empty = not stated)."""
    return frozenset(n for n, rx in _DIMENSION if re.search(rx, text or ""))


def _measure_label(sentence: str, at: int, previous: str, side_word: str = "", title_organ: Optional[str] = None) -> str:
    """Organ + the measure's own name ('fegato – dl lobo dx', 'milza – dl'): the words just
    before the value, back to the nearest punctuation, at most three. The organ is the one
    named last before the value, else in the sentence before, else in the exam title."""
    low = sentence.lower()
    head = re.split(r"[.,;:()–-]", low[:at])[-1]
    words = re.findall(r"[a-zà-ÿ0-9']+", head)
    while words and words[-1] in {"di", "da", "de", "del", "della", "a", "al", "in", "con", "per", "circa", "e"}:
        words.pop()                                    # 'iliaca sinistra di 4 mm' → 'iliaca sinistra'
    words = words[-3:]
    while words and words[0] in {"di", "da", "de", "del", "della", "a", "al", "in", "con", "per", "e"}:
        words.pop(0)                                   # 'con diametro bipolare' → 'diametro bipolare'
    if side_word and (not words or words[-1] != side_word):
        words.append(side_word)
    organ = _explicit_organ(low[:at]) or _explicit_organ(previous) or title_organ
    return " – ".join(x for x in (organ, " ".join(words)) if x) or _finding_label(sentence)


def _lesion_name(low: str) -> Optional[str]:
    return next((n for n, rx in _LESION if re.search(rx, low)), None)


def _measure_context(low: str, at: int, previous: str) -> str:
    """The words that say which part of the organ a value measures ('dell'aorta ascendente',
    'istmo ispessito'): the sentence up to the value, with the sentence before when the organ
    is named only there ('Aorta ascendente ectasica. Diametro 45 mm.')."""
    head = low[:at]
    return head if _explicit_organ(head) or not _explicit_organ(previous) else f"{previous.lower()} {head}"


def _measured_sentences(text: str, title: str = "") -> list[dict]:
    """Measured findings: sentences holding exactly one size (never 'A x B'), and sentences
    giving one size per side ('lobo dx 140 mm, sn 105 mm'), split into one finding per side.
    title: the exam's title, for the organ when no sentence names it ('Ecografia Tiroide' →
    'istmo 8 mm' is the thyroid's)."""
    out, previous = [], ""
    title_organ = _title_organ(title)
    for s in _sentences(strip_admin(text)):
        low = s.lower()
        sizes = _MEASURE.findall(low)
        numbers = re.findall(r"(?<![a-z\d.,])\d+(?:[.,]\d+)?", low)          # "17 e 15mm" holds two values
        stems = {w[:5] for w in re.findall(r"[a-zà-ÿ]{4,}", low) if w not in _TPL_STOP}
        if re.search(r"\d\s?[x×]\s?\d", low):
            previous = s
            continue
        if len(sizes) == 1 and len(numbers) == 1:
            value, unit = sizes[0]
            at = _MEASURE.search(low).start()
            out.append({"sentence": s, "stems": stems, "side": _side(s),
                        "label": _measure_label(s, at, previous, title_organ=title_organ),
                        "organ": _explicit_organ(low[:at]) or _explicit_organ(previous) or title_organ,
                        "context": _measure_context(low, at, previous), "dim": _dimension(low),
                        "lesion": any(re.search(rx, low) for _, rx in _LESION), "lesion_name": _lesion_name(low),
                        "mm": float(value.replace(",", ".")) * (10 if unit.lower() == "cm" else 1)})
        elif len(sizes) >= 2 and len(numbers) == len(sizes):
            pairs = list(_SIDE_VALUE.finditer(low))
            sides = [_side(m.group(1)) or ("sx" if m.group(1) == "sn" else None) for m in pairs]
            if len(pairs) == len(sizes) and None not in sides and len(set(sides)) == len(sides):
                at = pairs[0].start()
                for m, side in zip(pairs, sides):
                    # the shared name before the first value ('dl lobo') + this value's side word
                    out.append({"sentence": s, "stems": stems, "side": side,
                                "organ": _explicit_organ(low[:at]) or _explicit_organ(previous) or title_organ,
                                "context": _measure_context(low, at, previous),
                                "dim": _dimension(low), "lesion": any(re.search(rx, low) for _, rx in _LESION),
                                "lesion_name": _lesion_name(low),
                                "label": _measure_label(s, pairs[0].start(1), previous, m.group(1), title_organ),
                                "mm": float(m.group(2).replace(",", ".")) * (10 if m.group(3) == "cm" else 1)})
        previous = s
    return out


def _template_match(m: dict, candidates: list[dict]) -> Optional[dict]:
    scored = []
    for c in candidates:
        if c["side"] != m["side"] or not (m["stems"] | c["stems"]):
            continue
        scored.append((len(m["stems"] & c["stems"]) / len(m["stems"] | c["stems"]), c))
    scored.sort(key=lambda x: -x[0])
    if not scored or scored[0][0] < TEMPLATE_MIN:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < TEMPLATE_MARGIN:
        return None
    return scored[0][1]


def _organ_match(m: dict, current: list[dict], candidates: list[dict]) -> Optional[dict]:
    """An organ's own size worded differently in the two reports ('Milza … regolare (119 mm)'
    → 'Milza aumentata di volume (152 mm)'): same organ, side and kind of dimension, no lesion
    word, and exactly one such measurement in EACH report — otherwise no match."""
    def same(x):
        return x.get("organ") == m["organ"] and not x.get("lesion") and x["side"] == m["side"] and x["dim"] == m["dim"]
    if sum(same(x) for x in current) != 1:
        return None
    hits = [x for x in candidates if same(x)]
    return hits[0] if len(hits) == 1 else None


def _finding_label(sentence: str) -> str:
    words = re.sub(_MEASURE, "", sentence).strip(" .;:,()")
    return words[:70].rstrip() + ("…" if len(words) > 70 else "")


def measurement_trends(current_text: str, earlier: list[dict], current_date=None, title: str = "") -> list[str]:
    """The changes of measurement_changes as text lines (the prompt block and the DIAGNOSI)."""
    return [c["line"] for c in measurement_changes(current_text, earlier, current_date, title)]


def measurement_changes(current_text: str, earlier: list[dict], current_date=None, title: str = "",
                        include_new: bool = False) -> list[dict]:
    """earlier: dicts with date, text, title. For each measured finding of the current
    report, its size in earlier reports, found (1) by sentence template — the same
    wording, the same side, one clear best match — or, failing that, (2) by lesion type +
    organ + side when both reports hold exactly one such finding. Any ambiguity → no
    line. A change of ≥ 50 % within 90 days is flagged for verification: implausible for
    most findings, it may mean that one of the two reports is wrong. include_new also
    returns findings with no earlier size (history empty), for the first-detection trend."""
    cur_tpl = _measured_sentences(current_text, title)
    cur_key = extract_measures(current_text, title)
    counts: dict = {}
    for m in cur_key:
        counts[m["key"]] = counts.get(m["key"], 0) + 1
    by_sentence = {m["sentence"]: m for m in cur_key}

    def jac(a, b):
        return len(a["stems"] & b["stems"]) / len(a["stems"] | b["stems"]) if a["stems"] | b["stems"] else 0.0
    # a current finding with a same-wording twin in the same report cannot be told apart from it
    twins = {i for i, a in enumerate(cur_tpl) for j, b in enumerate(cur_tpl)
             if i != j and a["side"] == b["side"] and jac(a, b) >= TEMPLATE_MIN}
    lines = []
    for idx, m in enumerate(cur_tpl):
        if idx in twins:
            continue
        history = []
        for e in sorted(earlier, key=lambda e: e.get("date") or datetime.min):
            earlier_tpl = _measured_sentences(e.get("text") or "", e.get("title") or title)
            hit = _template_match(m, earlier_tpl)
            if hit is None:
                k = by_sentence.get(m["sentence"])
                if k and counts[k["key"]] == 1:
                    same = [x for x in extract_measures(e.get("text") or "", e.get("title") or title) if x["key"] == k["key"]]
                    # same lesion type, organ and side is not enough on its own: the wording must also overlap
                    if len(same) == 1:
                        other = next((c for c in _measured_sentences(same[0]["sentence"])), None)
                        if other and jac(m, other) >= KEY_MIN_OVERLAP:
                            hit = same[0]
            if hit is None and m.get("organ") and not m.get("lesion"):
                hit = _organ_match(m, cur_tpl, earlier_tpl)
            if hit is not None:
                history.append((e.get("date"), hit["mm"]))
        k = by_sentence.get(m["sentence"])
        label = (f"{k['key'][0]} {k['key'][1]}" + (f" {k['key'][2]}" if k["key"][2] else "")) if k else m["label"]
        if not history and include_new:
            lines.append({"label": label, "history": [], "mm": m["mm"], "previous_mm": None, "delta_mm": None,
                          "relative": None, "flagged": False, "line": "", "context": m.get("context", ""),
                          "organ": m.get("organ"), "lesion": m.get("lesion_name")})
        if history:
            past = ", ".join(f"{_mm(v)} ({_fmt_date(d)})" for d, v in history)
            last_date, last = history[-1]
            delta = m["mm"] - last
            line = (f"{label}: {past} → {_mm(m['mm'])} (referto attuale); "
                    f"differenza dall'ultimo: {'+' if delta >= 0 else '−'}{_mm(abs(delta))}")
            days = (current_date - last_date).days if current_date and last_date else None
            flagged = bool(last and abs(delta) / last >= MARKED_CHANGE and days is not None and 0 <= days <= MARKED_CHANGE_DAYS)
            if flagged:
                line += f" — variazione marcata in {days} giorni: da verificare"
            lines.append({"label": label, "history": history, "mm": m["mm"], "previous_mm": last, "delta_mm": delta,
                          "relative": (delta / last) if last else None, "flagged": flagged, "line": line,
                          "context": m.get("context", ""), "organ": m.get("organ"), "lesion": m.get("lesion_name")})
    return lines


def format_change(c: dict) -> str:
    """A measured change for the screen: 'fegato – dl lobo dx: 140 mm (25/03/2024) → 180 mm (+40 mm, +29 %)'."""
    past = ", ".join(f"{_mm(v)} ({_fmt_date(d)})" for d, v in c["history"])
    if not c["delta_mm"]:
        change = "invariata"
    else:
        sign = "+" if c["delta_mm"] > 0 else "−"
        change = f"{sign}{_mm(abs(c['delta_mm']))}" + (f", {sign}{abs(c['relative']) * 100:.0f} %" if c["relative"] else "")
    line = f"{c['label']}: {past} → {_mm(c['mm'])} ({change})"
    return line + (" — variazione marcata in poco tempo: da verificare" if c["flagged"] else "")


def imaging_direction_facts(changes: list[dict]) -> dict:
    """The measured size changes as the truth for size-direction words ("aumento della cisti",
    "milza ridotta rispetto al precedente"), in the shape of lab_direction_facts. One fact per
    subject — the lesion type when the measure is of a lesion, else the organ — so a word is
    contradicted only when every measure of that subject moved the other way. A direction stands
    only when a change reaches the comparison threshold (NUMERIC_THRESHOLD: smaller ones are
    reported as 'invariata') and no measure of the subject disagrees; flagged changes (possibly a
    misreading) give none. level is always None: whether an organ is enlarged is the radiologist's
    judgement, not a comparison."""
    groups: dict = {}
    for c in changes or []:
        if c.get("previous_mm") is None or c.get("relative") is None:
            continue
        if c.get("lesion"):
            key, rx = c["lesion"], dict(_LESION)[c["lesion"]]
        elif c.get("organ") in dict(_ORGAN_NOUN):
            key, rx = c["organ"], dict(_ORGAN_NOUN)[c["organ"]]
        else:
            continue
        g = groups.setdefault(f"img:{key}", {"name": key, "pattern": rx, "items": []})
        g["items"].append(c)
    facts = {}
    for k, g in groups.items():
        signs = {("up" if c["delta_mm"] > 0 else "down") for c in g["items"] if c["delta_mm"]}
        marked = any(abs(c["relative"]) >= clinical_values.NUMERIC_THRESHOLD for c in g["items"])
        flagged = any(c["flagged"] for c in g["items"])
        facts[k] = {"name": g["name"], "pattern": g["pattern"], "level": None, "prev": None,
                    "change": signs.pop() if len(signs) == 1 and marked and not flagged else None,
                    # an organ word inside a lesion's phrase ("cisti renale") names the lesion, not the organ
                    "not_after": None if g["items"][0].get("lesion") else "|".join(rx for _, rx in _LESION),
                    "lines": [format_change(c) for c in g["items"]]}
    return facts


def lab_direction_facts(current_values: Optional[dict], earlier: list[dict]) -> dict:
    """For each numeric parameter of the current report: where it lies against the range printed
    in its own report (level 'up' | 'down' | None) and how it moved since the latest earlier report
    of the same exam (change 'up' | 'down' | 'same' | None). The truth the direction words of the
    DIAGNOSI are checked against (core/grounding.py). Values are matched across reports as
    lab_trends and core/trends.py do (label_key, unit conversion)."""
    facts = {}
    for name, raw in (current_values or {}).items():
        entry = clinical_values.normalize_entry(name, raw)
        value = clinical_values._to_float(entry["value"]) if entry["kind"] == clinical_values.KIND_NUMERIC else None
        if value is None:
            continue
        key = clinical_values.label_key(name)
        prev = None
        for e in sorted(earlier or [], key=lambda e: e.get("date") or datetime.min):
            for n2, v2 in (e.get("values") or {}).items():
                if clinical_values.label_key(n2) != key:
                    continue
                past = clinical_values.normalize_entry(n2, v2)
                old = clinical_values._to_float(past["value"]) if past["kind"] == clinical_values.KIND_NUMERIC else None
                old = clinical_values._convert(old, past["unit"], entry["unit"]) if old is not None else None
                if old is not None:
                    prev = old                      # the latest earlier report wins (sorted by date)
                break
        facts[key] = {
            "name": name, "value": value, "unit": entry["unit"], "reference": entry["reference"] or None, "prev": prev,
            "level": {"sopra": "up", "sotto": "down"}.get(clinical_values.range_status(value, entry)),
            "change": None if prev is None else "up" if value > prev else "down" if value < prev else "same",
        }
    return facts


def lab_trends(current_values: Optional[dict], earlier: list[dict]) -> list[str]:
    """Laboratory: for each out-of-range current parameter, its value in earlier
    reports of the same exam (earlier: dicts with date, values)."""
    if not current_values:
        return []
    lines = []
    for name, entry in current_values.items():
        if not isinstance(entry, dict) or not entry.get("abnormal"):
            continue
        key = clinical_values.label_key(name)
        past = []
        for e in sorted(earlier, key=lambda e: e.get("date") or datetime.min):
            for n2, v2 in (e.get("values") or {}).items():
                if clinical_values.label_key(n2) == key and isinstance(v2, dict) and v2.get("value") not in (None, ""):
                    past.append(f"{v2['value']} {v2.get('unit', '')}".strip() + f" ({_fmt_date(e.get('date'))})")
                    break
        if past:
            now = f"{entry.get('value')} {entry.get('unit', '')}".strip()
            lines.append(f"{name}: {', '.join(past)} → {now} (referto attuale)")
    return lines
