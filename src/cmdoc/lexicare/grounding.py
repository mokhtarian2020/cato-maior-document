# backend/core/grounding.py
"""
Deterministic checks of the DIAGNOSI against the report (pipeline v2), applied after
MedGemma answers. A sentence that fails a check is removed and the report's own wording of
the findings it was about is put back in its place (verbatim, so correct content is not lost
with the error). The text shown contains only clinical content: what was removed and why is
kept in `verifica_diagnosi` (audit), not written into the DIAGNOSI. Nothing generated is ever
added: only report text, its sources and the comparison computed by rag_context. The checks
target the error types confirmed by hand in the RAG evaluation
(rag_evaluation/results/manual_verification.json):

  side        a finding stated on one side while the report states it on the other
              ('Mammella destra: nodulectomia' — report: 'Nodulectomia a sin')
  score       a classification that differs from the report ('Bosniak IIIf' — report: IIf)
  normal      a global 'normal / no anomalies' statement while the model itself listed
              abnormal findings ('Il rachide cervicale appare normale' + cervicoartrosi)
  diagnosis   an inflammatory ('-ite') or tumour-type ('-oma') diagnosis the report never names
              ('Colecistite acuta' for a regular, stone-free gallbladder; 'mioma' for a
              non-homogeneous myometrium)
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

from .icd10_client import is_normal_finding  # cmdoc: was a core/backend.core import shim
from .rag_context import normalize_title, strip_admin, _explicit_organ
from . import report_segmenter, finding_classifier

_RIGHT = re.compile(r"\b(dx|destr[oaie]|dex)\b", re.I)
_LEFT = re.compile(r"\b(sx|sn|sin|sinistr[oaie])\b", re.I)
_CLAUSE = re.compile(r"[.;,()]|\s-\s|\s–\s")     # PDF line breaks fall mid-sentence: not a boundary
_ORGAN_STEMS = ("mamm", "seno", "ren", "rene", "fegat", "epat", "polmo", "tiroi", "milz", "pancr", "colec", "prost",
                "utero", "annes", "ovai", "testi", "spall", "ginoc", "anca", "polso", "mano", "piede", "gomit",
                "lobo", "lobi", "lato", "sede", "regio", "lesio", "repert")
_STOP = {"della", "delle", "dello", "degli", "nella", "nelle", "nello", "negli", "sulla", "dalla", "presenza",
         "presente", "segni", "circa", "anche", "senza", "quadro", "referto", "esame", "paziente", "storia",
         "precedente", "precedenti", "attuale", "clinica"}

_SCORE = re.compile(r"\b(bosniak|bi-?rads|ti-?rads|lung-?rads|pi-?rads|li-?rads|o-?rads|c-?rads|gleason|kellgren)"
                    r"\s*(?:categoria\s*|grado\s*|tipo\s*)?([0-9]+[a-c]?|[ivx]+[a-f]?)\b", re.I)

# Pathological terms in the report body (used when the model listed no abnormal finding but
# still declared the exam normal); a negated sentence ("Non evidenza di lesioni") does not count.
_PATHOLOGY = re.compile(
    r"(artros|spondil|parodont|carie\b|lesion|nodul|cisti|calcol|litias|steatos|ernia|protrusion|ispessiment|"
    r"versament|addensament|frattur|enfisem|ateroma|stenos|ectasi|displasi|ipertrofi|scoliosi|osteofit|"
    r"recessione ossea|residui radicolari|lordosi ridott|ridotta (?:la )?(?:fisiologica )?lordosi|"
    r"ridott[ao] (?:l')?ampiezza|riduzione (?:dello|degli) spazi|"
    r"(?:volume|dimensioni) aumentat|aumentat\w* (?:di|per) (?:volume|dimension)|megali)", re.I)
_SCOPED = re.compile(r"^\W*(?:\w+\W+){0,3}?(?:a livello|a carico|in sede|nel|nella|nei|nelle|del|della|dei|delle)\b", re.I)
_GLOBAL_NORMAL = re.compile(
    r"\b(nessuna anomalia|non (?:ci sono|sono (?:presenti|state (?:rilevate|identificate))|si (?:rilevano|evidenziano|osservano)) "
    r"(?:\w+ ){0,2}anomali|non presenta(?:no)? (?:\w+ ){0,2}anomali|senza anomalie|"
    r"(?:esame|referto|risultat\w*|quadro)\b[^.]{0,60}\b(?:normal\w*|nella norma|nei limiti)|"
    r"\bappare (?:normale|nella norma)\b|\bsono normali\b|nessun valore anomalo|"
    r"non sono stati identificati (?:\w+ ){0,3}(?:fuori norma|anomal))", re.I)

_ITE = re.compile(r"\b([a-zà-ÿ]{5,}it[ei])\b", re.I)
_ITE_COMMON = {"eseguite", "riferite", "definite", "costituite", "favorite", "riunite", "visite", "partite",
               "inserite", "ricostruite", "trasferite", "sostituite", "seguite", "fornite", "suddivite", "spedite",
               "gestite", "chiarite", "riportite", "limite", "limiti", "credite", "unite", "uniti"}


def _side(text: str) -> Optional[str]:
    r, l = bool(_RIGHT.search(text)), bool(_LEFT.search(text))
    return "dx" if r and not l else "sx" if l and not r else None


def _finding_stems(text: str) -> set[str]:
    words = re.findall(r"[a-zà-ÿ]{5,}", text.lower())
    return {w[:5] for w in words if w not in _STOP and not _RIGHT.fullmatch(w) and not _LEFT.fullmatch(w)
            and not w.startswith(_ORGAN_STEMS)}


def _clauses(text: str) -> list[str]:
    return [c.strip() for c in _CLAUSE.split(re.sub(r"\s*\n\s*", " ", text or "")) if c and c.strip()]


def _side_conflict(sentence: str, report_clauses: list[tuple[set, Optional[str]]]) -> bool:
    for clause in _clauses(sentence):
        side = _side(clause)
        stems = _finding_stems(clause)
        if not side or not stems:
            continue
        scored = [(len(stems & s), sd) for s, sd in report_clauses if stems & s]
        if not scored:
            continue
        best = max(n for n, _ in scored)
        if best == 1 and sum(n == best for n, _ in scored) > 1:
            continue                      # one shared word, several candidate clauses: ambiguous
        sides = {sd for n, sd in scored if n == best and sd}
        if sides and side not in sides:
            return True
    return False


def _score_conflict(sentence: str, report: str) -> bool:
    found = {(s.lower().replace("-", ""), v.lower()) for s, v in _SCORE.findall(report)}
    for system, value in _SCORE.findall(sentence):
        key = system.lower().replace("-", "")
        report_values = {v for s, v in found if s == key}
        if value.lower() not in report_values:
            return True
    return False


def _global_normal(sentence: str) -> bool:
    """A whole-exam 'normal' statement — not one scoped to a structure
    ('Nessuna anomalia a livello linfonodale' is a local statement)."""
    for m in _GLOBAL_NORMAL.finditer(sentence):
        if not _SCOPED.search(sentence[m.end():]):
            return True
    return False


# Normal descriptions the shared ICD-10 filter does not recognise ("Seni costofrenici liberi")
_NORMAL_EXTRA = re.compile(r"\b(liber[oiae]|integr[oiae]|perv[ioae]|in asse|simmetric\w*|alitiasic\w*)\b", re.I)


# Words that contain a pathological stem without naming a pathology: "cisti" inside
# "colecisti", "litiasi" inside "alitiasica" (= without stones)
_NOT_PATHOLOGY = re.compile(r"^(colecist(i|i\w*ca)?$|alitiasic)", re.I)


_NEGATED_START = re.compile(r"^\W*(non|a?assenz[ae]|a?assent[ei]|senza|nessun[ao]?|né|indenn[ei])\b", re.I)   # "Aassenza": report typo


_NEGATION = re.compile(r"\b(non(?!\s+(?:è\s+|si\s+(?:può|puo)\s+|si\s+)?(?:escl|esclud))|senza|a?assenz[ae]|"
                       r"a?assent[ei]|nessun[ao]?|né|(?<!non )(?<!non è )esclud\w*|indenn[ei]|liber[oiae]\s+da)\b", re.I)
# Uncertainty is a finding to show, not a negation: "non è escludibile una fissurazione", "non si esclude"
_UNCERTAIN = re.compile(r"\bnon\s+(?:è\s+|si\s+(?:può\s+|puo\s+)?)?escl\w*|\bsospett\w*|\bdubbi\w*|da\s+verificare", re.I)


# Abnormal descriptions that are not disease names: only when affirmed ("non dilatate" is normal)
_DESCRIPTOR = re.compile(r"(disomogene|ispessit|ispessiment|dilatat|dilatazion|aumentat|ingrandit|iperecogen|"
                         r"ipoecogen|ipodens|iperdens|alterat|irregolar|reattiv|steatosic|grossolan|deformat|"
                         r"ateromasi|calcific|sovradistes|dismorf|accentuazion|bile spess|fango biliare|sludge|"
                         r"\besit[io]\b)", re.I)


def _descriptor_states(text: str) -> list[bool]:
    """For each abnormal descriptor: True if affirmed, False if negated."""
    return [aff for _, _, aff in _pathology_matches(text, _DESCRIPTOR)]


def _pathology_matches(text: str, rx=None):
    """(term, word, affirmed) for each pathological term: term is the matched stem ('artros'
    in 'gonartrosi' and in 'artrosi'), affirmed = not negated in the words before it."""
    text = text or ""
    breaks = r"\b(ma|tuttavia|però|eccett\w*|ove si|presenza di|(?<!non )(?:si segnala|si apprezza|si osserva|si rileva))\b"
    for m in (rx or _PATHOLOGY).finditer(text):
        a = max(text.rfind(c, 0, m.start()) for c in " \n(«',;:/") + 1
        b = re.search(r"\W|$", text[m.end():]).start() + m.end()
        word = text[a:b].lower()
        if _NOT_PATHOLOGY.match(word):
            continue
        # the sentence piece that holds the term: back to the last full stop, and to a capitalised word after
        # a lower-case one (a new sentence whose full stop the PDF lost: "… cerebrale Cisti aracnoidea")
        piece = re.split(r"(?<=[a-zà-ÿ])\s+(?=[A-ZÀ-Ý][a-zà-ÿ]{3,})", re.split(r"[.;]", text[:b])[-1])[-1]
        before = piece[: len(piece) - (b - a)]
        opened = bool(_NEGATED_START.search(before)) and not re.search(breaks, before, re.I)
        part = re.split(breaks, re.split(r"[,]", before)[-1], flags=re.I)[-1]
        yield m.group(0).lower(), word, not (opened or _NEGATION.search(part[-200:]))


def _affirmed_pathology(finding: str) -> bool:
    """A pathological term not negated in the words before it: 'Segni di cervicoartrosi con
    regolare ampiezza degli spazi' is abnormal although it contains 'regolare'."""
    return any(aff for _, _, aff in _pathology_matches(finding))


def _is_normal(finding: str) -> bool:
    finding = _NO_PRIORS.sub("", finding or "")
    if _NEGATED_START.search(finding):          # "Non evidenza di calcoli", "Assenza di versamento"
        return True
    if _affirmed_pathology(finding):
        return False
    states = _descriptor_states(finding)
    if any(states):                              # "Ecostruttura disomogenea", "pareti ispessite"
        return False
    if states:                                   # descriptors present, all negated: "Vie biliari non dilatate"
        return True
    return is_normal_finding(_NORMAL_EXTRA.sub("regolari", finding))


# Tumour-type diagnoses ("mioma", "angioma", "adenoma"): like '-ite', they must be named by the report
_OMA = re.compile(r"\b([a-zà-ÿ]{2,}om[ai])\b", re.I)
_OMA_COMMON = {"emisomi", "emisoma", "cromosomi", "cromosoma", "ribosomi", "ribosoma", "diplomi", "diploma",
               "aromi", "aroma", "assiomi", "assioma", "sintomi", "glaucoma", "idiomi", "idioma", "stoma", "stomi"}


# Reviewed equivalences: a report wording that names the same diagnosis in other words.
# Deliberately explicit and short — a general rule would be unsafe ('epatopatia', any liver
# disease, does NOT name 'epatite').
_NAMED_AS = {
    "parodontit": re.compile(r"\bparodontopati\w*|\bmalattia parodontale\b", re.I),   # periodontal disease = periodontitis
}


def _unnamed_diagnosis(sentence: str, sources: str) -> bool:
    words = _ITE.findall(sentence) + [w for w in _OMA.findall(sentence) if w.lower() not in _OMA_COMMON]
    for word in words:
        w = word.lower()
        if w in _ITE_COMMON:
            continue
        if any(w.startswith(root) and rx.search(sources) for root, rx in _NAMED_AS.items()):
            continue
        if not re.search(r"\b" + re.escape(w[:-1]) + r"[aeio]\b", sources, re.I):
            return True
    return False


def abnormal_findings(report_text: str, anomalie: Iterable[str] = ()) -> list[str]:
    """Abnormal findings, verbatim: the model's own (it copies report sentences), then
    report sentences naming a pathology that are not negated."""
    out = []
    for a in anomalie or []:
        for s in re.split(r"(?<=[.;])\s+|\n+", str(a or "").strip()):  # one sentence per finding
            if s and not _is_normal(s) and s not in out:
                out.append(s)
    for s in _report_sentences(report_text):
        key = re.sub(r"[^a-z0-9à-ÿ]+", " ", s.lower()).strip()
        if s and _PATHOLOGY.search(s) and not _is_normal(s) and not any(
                key in re.sub(r"[^a-z0-9à-ÿ]+", " ", o.lower()) for o in out):
            out.append(s)
    return out


def _pathology_stems(text: str) -> set[str]:
    """Stems of the words carrying a non-negated pathological term ('microlitiasi' → 'micro')."""
    return {w[:5] for _, word, aff in _pathology_matches(text) if aff
            for w in re.findall(r"[a-zà-ÿ]{4,}", word) if w not in _STOP}


def unmentioned_findings(report_text: str, history_text: str, title: str, limit: int = 5) -> list[dict]:
    """Abnormal findings of earlier reports of the same exam whose pathology the current
    report does not mention at all — not even negated ('non fratture' counts as mentioned).
    Verbatim, with their source; it does not say the finding has resolved."""
    if not title or not history_text:
        return []
    here = {t for t, _, _ in _pathology_matches(strip_admin(report_text))}
    out, seen = [], set()
    for b in history_blocks(history_text):
        if normalize_title(b["title"]) != normalize_title(title):
            continue
        for f in abnormal_findings(b["text"]):
            terms = {t for t, _, aff in _pathology_matches(f) if aff}
            key = re.sub(r"[^a-z0-9à-ÿ]+", " ", f.lower()).strip()
            if terms and not terms & here and key not in seen:
                seen.add(key)
                out.append({"finding": f, "title": b["title"], "date": b["date"]})
    return out[:limit]


def report_counterparts(sentence: str, findings: list[str]) -> list[str]:
    """The report's abnormal findings a removed sentence was about: they share a pathological
    term and either one more content word or the finding is short. Used to put the report's
    own wording back in place of the faulty sentence, so its correct content is not lost."""
    side = {"destr", "sinis", "bilat"}                 # the side may be what was wrong
    words, path = _attr_stems(sentence) - side, _pathology_stems(sentence)
    # a wrong '-ite' diagnosis is about the organ in its root: prostat-ite → prostat-a
    roots = {w.lower()[:-3][:7] for w in _ITE.findall(sentence) if w.lower() not in _ITE_COMMON and len(w) >= 8}
    out = []
    for f in findings:
        fw = _attr_stems(f) - side
        shared = words & fw
        same_organ = any(re.search(r"\b" + re.escape(r), f, re.I) for r in roots)
        if same_organ or (shared & path & _pathology_stems(f) and (len(shared) >= 2 or len(fw) <= 3)):
            out.append(f)
    return out


# Severity / extent grades a model may add on its own ("lieve aumento" for +29 %)
_GRADE = re.compile(r"\b(lievemente|liev[ei]|modest[oaie]|moderat[oaie]|marcat[oaie]|sever[oaie]|grav[ei]|"
                    r"important[ei]|significativ[oaie]|notevol[ei]|discret[oaie]|minim[oaie]|cospicu[oaie]|"
                    r"accentuat[oaie]|massiv[oaie]|avanzat[oaie])\b", re.I)


def strip_unsupported_grades(sentence: str, sources: str) -> tuple[str, list[str]]:
    """Delete a grade word the report and history never use (same stem): deletion adds
    nothing. A negated grade ('non significativo') is left alone — deleting the word would
    leave the negation dangling — and so is a sentence that would be emptied."""
    low_sources = (sources or "").lower()
    removed, out = [], sentence
    for m in reversed(list(_GRADE.finditer(sentence))):
        word = m.group(0)
        if re.search(r"\b" + re.escape(word.lower()[:4]), low_sources):
            continue
        if _NEGATION.search(sentence[:m.start()]) or re.search(r"\b(più|meno)\s+$", sentence[:m.start()], re.I):
            continue          # "non … significative", "più grave del": deleting the word would change the meaning
        out = out[:m.start()] + out[m.end():]
        removed.append(word)
    if not removed:
        return sentence, []
    out = re.sub(r"\s{2,}", " ", out).replace(" ,", ",").replace(" .", ".").replace("( ", "(").strip()
    out = re.sub(r"^([^\w]*)(\w)", lambda m: m.group(1) + m.group(2).upper(), out)
    if not re.findall(r"[a-zà-ÿ]{3,}", out.lower()):
        return sentence, []
    return out, removed[::-1]


def check(diagnosi: str, report_text: str, history_text: str = "", anomalie: Iterable[str] = ()) -> list[dict]:
    """One record per DIAGNOSI sentence that fails a check: {sentence, reasons}."""
    report_clauses = [(_finding_stems(c), _side(c)) for c in _clauses(report_text)]
    abnormal = abnormal_findings(report_text, anomalie)
    sources = f"{report_text}\n{history_text}"
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+", (diagnosi or "").strip()):
        if not sentence:
            continue
        reasons = []
        if _side_conflict(sentence, report_clauses):
            reasons.append("lato non coerente con il referto")
        if _score_conflict(sentence, report_text):
            reasons.append("classificazione diversa da quella del referto")
        if abnormal and _global_normal(sentence):
            reasons.append("giudizio di normalità in contrasto con i reperti")
        if _unnamed_diagnosis(sentence, sources):
            reasons.append("diagnosi non presente nel referto")
        if reasons:
            out.append({"sentence": sentence, "reasons": reasons})
    return out


# ── source attribution (done by the application: the 4B model's own citations were 2/14 correct) ──
ATTR_MIN = 0.5        # (tuned on 40 hand-labelled sentences; 0.975 on 40 others) share of the sentence's content words a source must contain to support it
ATTR_MARGIN = 0.1     # a history block must beat the current report and the other blocks by this much
_BLOCK = re.compile(r"^\[(R\d+)\]\s+(.+?)\s+del\s+(\S+)\s*\n", re.M)
_VALUE = re.compile(r"(?<![a-z\d.,])\d+(?:[.,]\d+)?|\d{1,2}/\d{1,2}/\d{2,4}", re.I)


def history_blocks(history_text: str) -> list[dict]:
    """The [Rn] blocks of the v2 history context: label, title, date, text."""
    out, starts = [], list(_BLOCK.finditer(history_text or ""))
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(history_text)
        body = history_text[m.end():end].split("\n\nANDAMENTO DELLE MISURE")[0]
        out.append({"label": m.group(1), "title": m.group(2), "date": m.group(3), "text": body})
    return out


def _attr_stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-zà-ÿ]{4,}", (text or "").lower()) if w not in _STOP}


def attribute(sentence: str, report_text: str, blocks: list[dict]) -> Optional[str]:
    """'C' (current report), a block label ('R1'…) or None (source not determined).
    The current report comes first: a citation is needed only for content taken from
    the history. A history block is chosen on a value found only there, or on clearly
    better word coverage than the current report and the other blocks."""
    words = _attr_stems(sentence)
    if not words:
        return None
    values = {v.replace(",", ".") for v in _VALUE.findall(sentence)}
    report_values = {v.replace(",", ".") for v in _VALUE.findall(strip_admin(report_text))}
    cov = {"C": len(words & _attr_stems(strip_admin(report_text))) / len(words)}
    for b in blocks:
        cov[b["label"]] = len(words & _attr_stems(b["text"])) / len(words)
    only_history = values - report_values
    if only_history:
        holders = [b["label"] for b in blocks if only_history <= {v.replace(",", ".") for v in _VALUE.findall(b["text"])}]
        if len(holders) == 1:
            return holders[0]
    if cov["C"] >= ATTR_MIN:
        return "C"
    ranked = sorted(((v, k) for k, v in cov.items() if k != "C"), reverse=True)
    if ranked and ranked[0][0] >= ATTR_MIN and ranked[0][0] - cov["C"] >= ATTR_MARGIN and \
            (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= ATTR_MARGIN):
        return ranked[0][1]
    return None


# ── the findings list (imaging and pathology reports): report sentences only ──
SHOW_MODEL_UNKNOWN = True   # a sentence the model chose that has no normal/abnormal vocabulary is shown
FINDING_MIN = 0.6     # share of a model item's content words a report sentence must hold to be its source


# "Non esibiti precedenti" (no earlier exams shown) is boilerplate: it must not negate the finding after it
_NO_PRIORS = re.compile(r"\bnon\s+(?:sono\s+stati\s+)?esibit[io]\s+(?:esami\s+|referti\s+)?precedenti\.?\s*", re.I)


def _report_sentences(report_text: str) -> list[str]:
    """The report's sentences (report_segmenter: body only, page headers and signatures removed,
    PDF line wraps joined, one finding per sentence); the request field and the
    "Non esibiti precedenti" boilerplate are not findings."""
    out = []
    for s in report_segmenter.sentences(report_text or ""):
        s = _NO_PRIORS.sub("", s).strip()
        if re.search(r"[a-zà-ÿ]{3,}", s) and not re.match(r"\W*quesito\b", s, re.I):
            out.append(s)
    return out


# What makes a report sentence a finding to show (imaging findings list), beyond _PATHOLOGY/_DESCRIPTOR:
# devices, post-surgical states, degenerative / positional changes (abnormal when affirmed) …
_ABNORMAL_EXTRA = re.compile(
    r"(pro?s?tes[ie]\b|protesic|pacemaker|\bpm\b|loop recorder|cateter\w*|sbilanciat\w*|\bbpco\b|bascula|ipotonic|"
    r"(?:volume|dimensioni)\s+ridott|ipotrofi|ipervascolar|incremento\s+(?:della\s+)?vascolarizz|"
    r"(?:tiroid|epat|pancreat|colecist|appendic|diverticol|bronch|polmon|sinus|tendin|bors|artr|spondil|prostat|"
    r"cist|pielonefr|gastr|col|esofag|vascul|miosit|fasc|capsul|sinov)it[ei]\b|"
    r"riduzione\s+della\s+(?:fisiologica\s+)?lordosi|aument\w*\s+(?:di\s+)?ampiezza|"
    r"trattament\w*\s+conservativ|otturazion|devitalizz|endodontic|fissurazion|lacerazion|rottur|"
    r"\bampi[oae]?\b.{0,30}spazi\s+liquoral|spazi\s+liquoral\w*.{0,20}\bampi[oae]?\b|drenaggio|fissatore|espansore|cerchiaggio|"
    r"\bstent|\bclips?\b|mezzi di sintesi|osteosintesi|(?<!qu)esit[io]\b|ablat[ao]\b|asportat|ectomi|sternotomi|\bquart\b|"
    r"exeresi|cementoplastic|stabilizzazione|diverticol|angiom|scleros|vacuum|scolio|valgism|varism|cuneizz|"
    r"demineralizz|osteopeni|osteoporo|atrofi|ipoperfusion|gastrectasi|risalit|obliterat|ipoespans|inversion|"
    r"mete?r?orism|quota fluida|falda\s+fluid|fibrotic|inomogene|colecisti\s+non\s+visualizzat|incrementat|"
    r"(?:nucleo|milza|nodulo)\s+(?:splenic[oa]\s+)?accessori|assent[ei] alcuni elementi|edentul|nodulazion|"
    r"meningiom|ingrandit|arrosat|ipertrofic|ernia|\w{3,}cele\b|laparocel|sublussaz|lussaz|deformit|impegno\s+mediastinic|"
    r"ridott[ao]\s+(?:la\s+)?(?:altezza|ampiezza)|riduzione\s+(?:dell'|della\s+)?(?:altezza|ampiezza)|reliquat|"
    r"alterazion|tumefazion|asimmetri|tendinopat|tendinos|entesopat|tenosinov|rettilineizz|"
    r"assent[ei]\s+(?:alcuni|numerosi|diversi|vari|molti|multipli|più)\s+elementi|\bassent[ei]\s+\d{2}\b|"
    r"\binclus[oi]\s+\d{2}\b|\bmorso\b|malocclus|ritenut[oi]\s+(?:\d{2}|in\s+sede|gli)|persistenza\s+di\s+\d{2}|"
    r"\w*(?:adenom|fibrom|lipom|miom|carcinom|linfom|melanom|granulom|amartom|odontom|osteom|condrom|"
    r"papillom|ematom|sarcom|gliom|neurinom|schwannom|mielom)(?:a|i|atos\w*|ios\w*)\b|\w*ateroma\w*|"   # not "miometrio"
    r"\w{3,}pati[ae]\b)", re.I)
# … and what makes it a normal one when nothing abnormal is affirmed
_NORMAL_WORDS = re.compile(
    r"((?<!dis)(?<!in)omogene|(?<!ir)r\w?egolar|nella norma|nei limiti|normal|c?onservat|aspecific|millimetric|\bliber[oiae]\b|integr[oiae]\b|"
    r"\bpervi|allineat|riconoscibil|dentizione\s+mista|normocentrat|avvolgent|a\s+spigolo|\btipo\s*1\s*[ab]?\b|"
    r"è\s+stabile|per\s+il\s+resto|senza\s+anomalie|da\s+fase\s+funzionale|"
    r"\bnon\s+(?:evidenz\w*|evident\w*|visibil\w*|apprezzabil\w*|si\s+(?:osserv|apprezz|rilev)\w*)|\bin asse\b|\bbuon[oa]\b|transonic|normoestofless|normopneumatizz|non megalic|"
    r"non aneurismatic|privi di|involut|involuzione|fisiologic|centrat|conformat|opacizzat|\breplet|\bdeplet|"
    r"\bdistes[ao]\b|\bneutr[oa]\b|alitiasic|anteroversofless|mediano|(?<!a)simmetric|\bdap\b|diametr|della norma|\bnormo\w+|pareti\s+sottil|tipo\s+[a-d]\s+(?:di\s+)?acr|"
    r"struttura\s+(?:fibro.?adiposa|densa|giovanile|adenosica|fibroghiandolare))", re.I)
_NOT_A_FINDING = re.compile(r"^\W*(esame\s+(?:ostacolato|limitato|eseguito)|si\s+(?:raccomanda|consiglia)|"
                            r"necessari[oa]|utile|consigliat|per\s+la\s+corretta|da\s+correlare|"
                            r"\[paziente\])|\bsi\s+(?:consiglia|raccomanda)\b", re.I)
_LIMIT_START = re.compile(r"^\W*esame\s+(?:ostacolato|limitato)", re.I)   # a limit of the exam, whatever it mentions


_NORMAL_TISSUE = re.compile(r"(?:aree\s+di\s+)?(?:maggior(?:e)?\s+)?addensamento(?:\s+ghiandolare)?(?=\s+(?:prevalentemente\s+)?ai\s+q)|"
                            r"(?:maggior(?:e)?\s+)?addensamento\s+ghiandolare|più\s+addensat\w+\s+a\s+livello\s+central\w*", re.I)
_BREAST = re.compile(r"\bacr\b|parenchimo.?stromal|ghiandolar|mammell|mammar|\bseno\b|\bq[si][ei]\b|quadranti", re.I)
_BREAST_DENSITY = re.compile(r"addensat\w*|addensament\w*|\bdens[ao]\b|compatt[ao]\b|micronodular\w*|parvinodular\w*", re.I)
_LIMITATION = re.compile(r"per\s+(?:interposto|abbondante|notevole|marcato)?\s*meteorismo|ostacolat\w*\s+dal\w*\s+(?:\w+\s+)?meteorismo", re.I)
_NEGATED_AFTER = re.compile(r"\b(assent[ei]|negativ[oi]|non\s+(?:evidente|apprezzabile|rilevabile))\s*[.;]?\s*$", re.I)


def finding_status(sentence: str) -> str:
    """'abnormal' (an abnormality is affirmed), 'normal' (normal or negated description),
    'not_finding' (technique, advice, administrative) or 'unknown'."""
    s = _NO_PRIORS.sub("", sentence or "")
    s = re.sub(r"^.*\[paziente\][^A-Za-zÀ-ÿ]*(?:[A-Z][A-Za-z ]+ li,?\s*)?\d{1,2}/\d{1,2}/\d{2,4}\s*", "", s)   # header up to its date
    if not re.search(r"[a-zà-ÿ]{3,}", s):
        return "not_finding"     # an all-capitals exam title / header line
    if _LIMIT_START.search(s):
        return "not_finding"
    s = re.sub(r"(?i)(mente)(non)\b", r"\1 \2", s)          # "Bilateralmentenon visibilità": a lost space
    advice = bool(_NOT_A_FINDING.search(s))
    # normal breast tissue and density / parenchymal pattern of the breast are descriptions, not findings
    breast_density = bool(_NORMAL_TISSUE.search(s)) or bool(_BREAST.search(s) and _BREAST_DENSITY.search(s))
    s = _NORMAL_TISSUE.sub(" ", s)
    if _BREAST.search(sentence or ""):
        s = _BREAST_DENSITY.sub(" ", s)
    s = _LIMITATION.sub(" ", s)                    # "per interposto meteorismo": a limit of the exam, not a finding
    if _NEGATED_AFTER.search(s) and len(list(_pathology_matches(s, _ABNORMAL_EXTRA))) + \
            len(list(_pathology_matches(s, _PATHOLOGY))) <= 1:
        return "normal"          # "Impegno mediastinico assente": the negation comes after the term
    affirmed = [aff for rx in (_PATHOLOGY, _DESCRIPTOR, _ABNORMAL_EXTRA) for _, _, aff in _pathology_matches(s, rx)]
    if any(affirmed):
        return "abnormal"        # also inside advice: "… in pattern ecografico di tireopatia cronica"
    if _UNCERTAIN.search(s) and re.search(r"\bnon\s+(?:è\s+|si\s+(?:può\s+|puo\s+)?)?escl", s, re.I):
        return "abnormal"        # "non è escludibile una iniziale fissurazione": uncertain, shown
    if advice:
        return "not_finding"
    if not re.sub(r"(?i)\d+(?:[.,]\d+)?\s*(?:mm|cm|ml|cc)\b|\b(?:lobo|lobi|istmo|dx|sx|sn|destr\w*|sinistr\w*|ap|dap|dl|dt|sin|"
                  r"diam\w*|mm|cm|ml|cc|e|ed|in|di|a)\b|[\d.,:;()•\-–]", "", s).strip():
        return "normal"          # a line of measurements only
    if affirmed or _NEGATED_START.search(s) or _NORMAL_WORDS.search(s) or breast_density:
        return "normal"          # every abnormal term negated, or a normal description
    return "unknown"


def ground_findings(anomalie: Iterable[str], report_text: str, use_classifier: bool = True) -> tuple[list[str], list[dict]]:
    """The findings list as the report's own sentences, in report order: each model item is
    mapped to the report sentence it comes from (an altered item — 'Bosniak IIIf' — shows the
    report's wording), items the report does not contain are dropped, normal sentences are
    dropped, and abnormal sentences the model left out are added. Nothing is ever written
    that the radiologist did not write. Returns (findings, audit)."""
    sents = _report_sentences(report_text)
    stems = [_attr_stems(x) for x in sents]
    selected, audit = set(), []
    for a in anomalie or []:
        for part in re.split(r"(?<=[.;])\s+", str(a or "").strip()):
            w = _attr_stems(part)
            if not w:
                continue
            score, i = max(((len(w & st) / len(w), i) for i, st in enumerate(stems)), default=(0, None))
            if i is None or score < FINDING_MIN:
                audit.append({"item": part, "action": "rimosso", "reason": "non presente nel referto"})
            else:
                selected.add(i)
                if re.sub(r"\W+", " ", part).strip().lower() not in re.sub(r"\W+", " ", sents[i]).lower():
                    audit.append({"item": part, "action": "sostituito", "by": sents[i]})
    probs = finding_classifier.probabilities(sents) if use_classifier else None
    thr = finding_classifier.threshold() if probs is not None else None
    out = []
    for i, x in enumerate(sents):
        status = finding_status(x)
        learned = probs is not None and probs[i] >= thr and status != "not_finding"
        # shown: an abnormality affirmed by the rules OR recognised by the learned detector (it can only add,
        # never hide), or a sentence the model chose that reads neither normal nor non-finding
        if status == "abnormal" or learned or (i in selected and status == "unknown" and SHOW_MODEL_UNKNOWN):
            out.append(x)
            if status != "abnormal" and learned and i not in selected:
                audit.append({"item": x, "action": "aggiunto", "reason": "rilevato dal classificatore",
                              "probabilita": round(probs[i], 3)})
            elif i not in selected:
                audit.append({"item": x, "action": "aggiunto", "reason": "reperto del referto non elencato dal modello"})
        elif i in selected:
            audit.append({"item": x, "action": "rimosso", "reason": "reperto nella norma" if status == "normal" else "non è un reperto"})
    return out, audit


# ── the findings list of a laboratory report: the laboratory's own values and flags ──
_LAB_NOT_ANALYTE = re.compile(r"^(?:data|pagina|pag|cod|codice|ambulatoriale|tel|telefono|nosologico|accettat|"
                              r"refertat|d\.?\s*nasc|provenienza|richiest|sig|c\.?f)", re.I)
_LAB_REFERENCE = re.compile(r"\d|assent|negativ|positiv|abnormal|normal", re.I)
_STARRED = re.compile(r"(?:\*\s*([0-9]+(?:[.,][0-9]+)?))|(?:([0-9]+(?:[.,][0-9]+)?)\s*\*)")


def _in_text(fragment: str, text: str) -> bool:
    return bool(fragment) and re.sub(r"\s+", " ", fragment).strip().lower() in re.sub(r"\s+", " ", text).lower()


def _starred_near(name: str, val: str, text: str) -> bool:
    """The laboratory's own abnormal mark ('*') next to THIS analyte's value: searched just
    after the analyte's name, never anywhere in the report (another analyte may share the number)."""
    for m in re.finditer(r"(?<![A-Za-zÀ-ÿ])" + re.escape(name) + r"(?![A-Za-zÀ-ÿ])", text, re.I):
        window = text[m.end(): m.end() + 80]
        hit = re.search(r"(?<![0-9.,])" + re.escape(val) + r"(?![0-9])", window)
        if hit:
            around = window[max(0, hit.start() - 3): hit.end() + 3]
            return "*" in around
    return False


def lab_findings(report_text: str, values: dict) -> tuple[list[str], list[dict]]:
    """The abnormal results of a laboratory report, each verifiable in the report: a value is
    listed if the laboratory starred it ('88,3 *') or it lies outside its printed range; every
    starred value of the report is listed (including the second, absolute value of a
    differential count); a free-text sediment description is kept verbatim. The model's
    own list is not used: it may omit or alter values. Returns (findings, audit)."""
    from .pdf_parser import compare_value_to_reference      # imported here: avoids an import cycle (cmdoc: was a shim)
    text = report_text or ""
    out, audit, listed, numeric_names = [], [], set(), set()
    for name, v in (values or {}).items():
        val, unit, ref = str(v.get("value") or "").strip(), str(v.get("unit") or "").strip(), str(v.get("reference") or "").strip()
        qualitative = bool(re.fullmatch(r"(?i)assent[ei]|negativ[oi]|positiv[oi]|present[ei]|[A-ZÀ-Ý ]*\b(?:ABNORMALE|TRACCE)\b", val))
        if not val or _LAB_NOT_ANALYTE.match(name) or not re.search(r"[A-Za-zÀ-ÿ]{2,}", name) \
                or not (re.fullmatch(r"[0-9]+(?:[.,][0-9]+)?", val) or qualitative):
            continue                                     # page junk, or a word read as a value ("SIERICA")
        if not (_in_text(name, text) and _in_text(val, text)):
            audit.append({"item": f"{name}: {val}", "action": "rimosso", "reason": "valore non trovato nel referto"})
            continue
        numeric_names.add(name.upper())
        ref = ref if _LAB_REFERENCE.search(ref) and len(ref) <= 40 else ""
        if _starred_near(name, val, text) or (ref and compare_value_to_reference(val, ref)):
            out.append(f"{name}: {val}" + (f" {unit}" if unit else "") + (f" (rif. {ref})" if ref else ""))
            listed.add((name.upper(), val))
    # starred values the parser did not extract (second column of a differential count, a split name)
    lines = [l.strip() for l in text.splitlines()]
    for i, line in enumerate(lines):
        for m in _STARRED.finditer(line):
            num = m.group(1) or m.group(2)
            lead = re.match(r"\s*([A-Za-zÀ-ÿ'/ ]{2,40}?)\s+(?=[0-9])", line)   # "Proteine 30 * mg/dl 0 - 10"
            here = line.split(":", 1)[0].strip() if ":" in line else lead.group(1).strip() if lead else \
                re.sub(r"[*0-9.,\s]+", " ", line).strip()                # a name on the same line ("Proteine: 45 *", "MON 4,4 *")
            name = here if re.fullmatch(r"[A-Za-zÀ-ÿ'/ ]{2,40}", here or "") else next(
                (lines[j] for j in range(i - 1, max(-1, i - 6), -1)
                 if re.fullmatch(r"[A-Za-zÀ-ÿ'/ ]{2,40}", lines[j] or "") and not _LAB_NOT_ANALYTE.match(lines[j])), None)
            if not name or (name.upper(), num) in listed or any(n == num for x, n in listed if x in name.upper()):
                continue
            rng = next((lines[j] for j in range(i + 1, min(len(lines), i + 3)) if re.fullmatch(r"[0-9.,]+\s*[-–]\s*[0-9.,]+", lines[j])), "")
            label = f"{name.strip()} (altro valore)" if any(x in name.upper() for x in numeric_names) else name.strip()
            out.append(f"{label}: {num}" + (f" (rif. {rng})" if rng else ""))
            listed.add((name.upper(), num))
            audit.append({"item": out[-1], "action": "aggiunto", "reason": "valore segnalato (*) dal laboratorio"})
    sed = re.search(r"SEDIMENTO\s*:?\s*([^\n]*(?:\n(?!\s*fine referto)[^\n]+)?)", text, re.I)
    if sed:
        desc = re.sub(r"\s+", " ", sed.group(1)).strip(" -")
        if desc and not re.search(r"\b(negativ|nella norma|assenti\b|non significativ)", desc, re.I):
            out.append(f"Sedimento: {desc}")
    return out, audit


# ── direction of laboratory values in the DIAGNOSI ──────────────────────────
# The 4B model states directions ("aumento della creatinina e dell'emoglobina") from numbers it
# compares unreliably, and stretches one word over coordinated parameters. The application knows
# each direction exactly (core/rag_context.lab_direction_facts), so every claim is checked.
_UP = re.compile(r"\b(aument\w*|increment\w*|rialz\w*|elevat\w*|innalz\w*|cresc\w*|superior\w*|alt[oaie])\b", re.I)
_DOWN = re.compile(r"\b(diminu\w*|riduz\w*|ridott\w*|calo|calat\w*|bass[oaie]|abbass\w*|decrem\w*|decresc\w*|inferior\w*)\b", re.I)
_LEVEL_NORMAL = re.compile(r"\b(nella norma|nei limiti|entro i limiti|nel range|normal[ei]|regolar[ei])\b", re.I)
_DIR_NEGATED = re.compile(r"\b(non|senza|nessun\w*|né)\b[^,;.]{0,25}$", re.I)
_OF_NEXT = re.compile(r"^\W*(?:[a-zà-ÿ]+\W+){0,2}?(?:di|del|della|dello|dei|degli|delle|dell|d)\b", re.I)
_PARAM_SYNONYMS = {"emoglobina": ("hb", "hgb"), "egfr": ("filtrato glomerulare", "filtrazione glomerulare", "gfr", "vfg"),
                   "glucosio": ("glicemia",), "glicemia": ("glucosio",), "proteina c reattiva": ("pcr",)}
_DIR_WORDS = {"up": "in aumento / elevato", "down": "in diminuzione / ridotto", "normal": "nella norma"}


def _num(x) -> str:
    return f"{x:g}".replace(".", ",") if isinstance(x, (int, float)) else str(x)


# imaging: only words that state a change of size, in a clause that compares with an earlier exam —
# "aumentato di volume" alone is the radiologist's judgement of size, "superiore" an anatomical pole
_UP_SIZE = re.compile(r"\b(aument\w*|increment\w*|cresc\w*|accresc\w*|ingrand\w*|progression\w*)\b", re.I)
_DOWN_SIZE = re.compile(r"\b(diminu\w*|riduz\w*|ridott\w*|ridimension\w*|regress\w*|decresc\w*|calo)\b", re.I)
_COMPARATIVE = re.compile(r"rispetto|preceden|controllo|confront|evoluzion|variazion|nel\s+tempo|ulterior|→|"
                          r"\bda\s+\d|\bpassat|\battual|\bora\b|\bprima\b", re.I)


def _param_mentions(clause: str, facts: dict) -> list[tuple[int, int, str]]:
    found = set()
    for key, f in facts.items():
        name = f["name"].lower()
        rxs = [rf"(?<![a-zà-ÿ0-9])(?:{f['pattern']})"] if f.get("pattern") else \
            [rf"(?<![a-zà-ÿ0-9]){re.escape(n)}(?![a-zà-ÿ0-9])" for n in (name, *_PARAM_SYNONYMS.get(name, ()))]
        for rx in rxs:
            for m in re.finditer(rx, clause, re.I):
                # the same noun phrase: back to the last conjunction ("cisti renale" | "cisti e milza")
                phrase = re.split(r"\b(?:e|ed|con|mentre|ma)\b", clause[:m.start()], flags=re.I)[-1]
                if f.get("not_after") and re.search(f["not_after"], phrase, re.I):
                    continue
                found.add((m.start(), m.end(), key))
    return sorted(found)


def direction_claims(sentence: str, facts: dict, comparative_only: bool = False) -> list[tuple[str, str]]:
    """(parameter key, 'up' | 'down' | 'normal') for each parameter the sentence gives a direction.
    A nominal word ("aumento della X e dell'Y") governs the parameters that follow it in the
    clause; an adjectival one ("X elevata", "Y in diminuzione") the parameter before it. Negated
    words ("non si osserva aumento") claim nothing. comparative_only (imaging sizes): only words
    of change, in a clause comparing with an earlier exam (marker in it or opening the next one)."""
    claims = []
    clauses = re.split(r"[.;,()]|\s-\s|\s–\s", sentence or "")
    words = ((_UP_SIZE, "up"), (_DOWN_SIZE, "down")) if comparative_only else \
        ((_UP, "up"), (_DOWN, "down"), (_LEVEL_NORMAL, "normal"))
    for i, clause in enumerate(clauses):
        if comparative_only and not (_COMPARATIVE.search(clause) or
                                     (i + 1 < len(clauses) and _COMPARATIVE.match(clauses[i + 1].strip()))):
            continue
        mentions = _param_mentions(clause, facts)
        if not mentions:
            continue
        events = [(a, "M", key) for a, _, key in mentions]
        for rx, d in words:
            for m in rx.finditer(clause):
                if _DIR_NEGATED.search(clause[:m.start()]):
                    continue
                pre = d != "normal" and _OF_NEXT.match(clause[m.end():]) and any(a > m.end() for a, _, _ in mentions)
                events.append((m.start(), "pre" if pre else "post", d))
        current, last, claim = None, None, {}
        for _, kind, val in sorted(events):
            if kind == "M":
                last = val
                if current:
                    claim[val] = current
            elif kind == "pre":
                current = val
            elif last:
                claim[last] = val
        claims += list(claim.items())
    return claims


def direction_conflicts(sentence: str, facts: dict, comparative_only: bool = False,
                        exempt: Iterable[tuple[str, str]] = ()) -> tuple[list[dict], list[str]]:
    """Claims the values contradict, and every parameter the sentence names. "aumento" may mean
    above the range or risen since the last report: a claim is contradicted only when it is wrong
    in both senses (a value above range but falling is not contradicted by either word).
    exempt: claims the report itself makes (report_claims) — the radiologist's, never overruled."""
    conflicts, exempt = [], set(exempt)
    for key, claim in direction_claims(sentence, facts, comparative_only):
        if (key, claim) in exempt:
            continue
        f = facts[key]
        if claim == "normal":
            wrong = f["level"] in ("up", "down")
        else:
            allowed = {x for x in (f["level"], f["change"]) if x in ("up", "down")}
            wrong = bool(allowed) and claim not in allowed
        if wrong and all(c["parametro"] != f["name"] for c in conflicts):
            conflicts.append({"parametro": f["name"], "chiave": key, "indicato": _DIR_WORDS[claim],
                              "valori": facts_sentence([key], facts)})
    named = list(dict.fromkeys(key for _, _, key in _param_mentions(sentence, facts)))
    return conflicts, named


def report_claims(report_text: str, facts: dict) -> set:
    """The size-direction claims the report itself makes in comparing with an earlier exam."""
    return {c for s in re.split(r"(?<=[.!?])\s+|\n+", report_text or "") if s
            for c in direction_claims(s, facts, comparative_only=True)}


def screen_reading(reading: str, report_text: str = "", lab_facts: Optional[dict] = None,
                   imaging_facts: Optional[dict] = None) -> tuple[str, list[dict]]:
    """The model's comparison reading ('Analisi del confronto') without the sentences whose
    direction the values contradict (laboratory values: both senses; sizes: comparative words,
    unless the report says the same). The system part beside it already states the right
    numbers. Returns (kept text, removed sentences with the conflicts, for the audit)."""
    exempt = report_claims(report_text, imaging_facts) if imaging_facts else set()
    kept, removed = [], []
    for sent in (x for x in re.split(r"(?<=[.!?])\s+", (reading or "").strip()) if x):
        conflicts = (direction_conflicts(sent, lab_facts)[0] if lab_facts else []) + \
            (direction_conflicts(sent, imaging_facts, True, exempt)[0] if imaging_facts else [])
        if conflicts:
            removed.append({"sentence": sent, "direzione": conflicts})
        else:
            kept.append(sent)
    return " ".join(kept), removed


def facts_sentence(keys: Iterable[str], facts: dict) -> str:
    """The parameters' values, position against the reference and change, stated from the data."""
    parts = []
    for key in keys:
        f = facts[key]
        if f.get("lines"):                      # measured sizes: the computed comparison lines
            parts.append("; ".join(f["lines"]))
            continue
        unit = f" {f['unit']}" if f.get("unit") else ""
        bits = []
        if f["level"] in ("up", "down"):
            bits.append("sopra il riferimento" if f["level"] == "up" else "sotto il riferimento")
        elif f.get("reference"):
            bits.append("nel riferimento")
        if f["change"]:
            moved = {"up": "in aumento", "down": "in diminuzione", "same": "stabile"}[f["change"]]
            bits.append(f"{moved} rispetto al controllo precedente ({_num(f['prev'])}{unit})")
        parts.append(f"{f['name']} {_num(f['value'])}{unit}" + (f": {', '.join(bits)}" if bits else ""))
    text = "; ".join(parts)
    return (text[:1].upper() + text[1:] + ".") if text else ""


def finalize(ai: dict, report_text: str, history_text: str = "", comparison: Iterable[str] = (),
             title: str = "", lab_facts: Optional[dict] = None, imaging_facts: Optional[dict] = None) -> dict:
    """Apply the checks to ai['diagnosi']; the computed comparison and the earlier findings not
    cited are returned as separate fields (confronto_misure, reperti_precedenti_non_citati).
    Returns a new dict; ai['verifica_diagnosi'] lists what was removed, why and what was
    put back (for audit — not shown in the DIAGNOSI text)."""
    if not ai or ai.get("errore"):
        return ai
    diagnosi = (ai.get("diagnosi") or "").strip()
    issues = check(diagnosi, report_text, history_text, ai.get("anomalie") or [])
    # laboratory: every direction word against the computed values; imaging: size changes stated
    # as such against the measured ones, unless the report itself states the same
    facts, comparative = (lab_facts, False) if lab_facts else (imaging_facts, True)
    if facts:
        by_sentence = {i["sentence"]: i for i in issues}
        exempt = report_claims(report_text, facts) if comparative else set()
        for sent in (x for x in re.split(r"(?<=[.!?])\s+", diagnosi) if x):
            conflicts, named = direction_conflicts(sent, facts, comparative, exempt)
            if not conflicts:
                continue
            rec = by_sentence.get(sent)
            if rec is None:
                rec = by_sentence[sent] = {"sentence": sent, "reasons": []}
                issues.append(rec)
            rec["reasons"].append("direzione dei valori non coerente con i risultati")
            rec["direzione"] = conflicts
            rec["correzione"] = facts_sentence([c["chiave"] for c in conflicts] if comparative else named, facts)
    failed = {i["sentence"]: i for i in issues}
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", diagnosi) if s]
    findings = [f for f in abnormal_findings(report_text) if _pathology_stems(f)]   # the report only, never the model

    def covered(f: str, text: str) -> bool:
        fw = _attr_stems(f)
        organ = _explicit_organ(f)
        if organ and organ != _explicit_organ(text) and not re.search(organ[:5], text, re.I):
            return False                       # another organ: "Fegato aumentato" does not cover the prostate
        return bool(fw) and len(fw & _attr_stems(text)) / len(fw) >= ATTR_MIN

    kept, quoted, grades = [], [], []     # quoted: report findings put back in place of a removed sentence
    survivors = " ".join(s for s in sentences if s not in failed)
    for s in sentences:
        if s not in failed:
            clean, words = strip_unsupported_grades(s, f"{report_text}\n{history_text}")
            if words:
                grades.append({"sentence": s, "removed_words": words})
            kept.append(clean)
            continue
        if failed[s].get("correzione"):           # the values themselves replace the wrong directions
            back = [failed[s]["correzione"]]
            failed[s]["replaced_by"] = back
            quoted += back
            kept += back
            continue
        if any("normalità" in r for r in failed[s]["reasons"]):
            back = [f for f in findings if f not in quoted][:3]      # the findings the 'normal' claim contradicted
        else:
            back = report_counterparts(s, findings)
        back = [f for f in back if f not in quoted and not covered(f, survivors)]
        failed[s]["replaced_by"] = back
        quoted += back
        kept += [f if f.endswith(".") else f + "." for f in back]
    blocks = history_blocks(history_text)
    sources = {}
    by_label = {b["label"]: b for b in blocks}
    tagged = []
    for sent in kept:
        src = "C" if sent.rstrip(".") in {q.rstrip(".") for q in quoted} else \
            attribute(sent, report_text, blocks) if blocks else None
        if blocks or src == "C":
            sources[sent] = src
        if src and src != "C":
            b = by_label[src]
            sent = sent.rstrip() + f" (fonte: {b['title']} del {b['date']})"
        tagged.append(sent)
    text = " ".join(tagged).strip()
    if quoted and not survivors.strip():
        text = "Reperti principali riportati dal referto: " + text     # nothing of the model's text survived
    if issues and not text:
        # nothing of the model's synthesis survived: show the report's own abnormal findings, verbatim
        found = abnormal_findings(report_text)[:3]     # the report only: the model's list may hold normal or wrong items
        text = ("Reperti principali riportati dal referto: " + " ".join(f if f.endswith(".") else f + "." for f in found)
                if found else "Sintesi automatica non disponibile: consultare il referto.")
    comparison = list(comparison or [])                       # shown in their own boxes (api/analyze.py),
    earlier = unmentioned_findings(report_text, history_text, title)   # not inside the DIAGNOSI text
    esami, esami_rimossi = check_suggestions(ai.get("esami_consigliati") or [], report_text, history_text)
    return {**ai, "diagnosi": text, "diagnosi_modello": diagnosi, "verifica_diagnosi": issues,
            "confronto_misure": comparison, "fonti_diagnosi": sources, "reperti_precedenti_non_citati": earlier,
            "gradi_rimossi": grades, "esami_consigliati": esami, "esami_rimossi": esami_rimossi}


def check_suggestions(suggestions: Iterable[str], report_text: str, history_text: str = "") -> tuple[list[str], list[dict]]:
    """Same rule as the DIAGNOSI: a suggested follow-up may not rest on an inflammatory ('-ite')
    or tumour-type ('-oma') diagnosis that neither the report nor the patient's history names
    ('Follow-up per la colecistite' for a stone-free, regular gallbladder). Such a suggestion is
    dropped, never rewritten; returns (kept, removed with the reason) for the audit trail."""
    sources = f"{report_text}\n{history_text}"
    kept, removed = [], []
    for s in suggestions:
        s = str(s).strip()
        if not s:
            continue
        if _unnamed_diagnosis(s, sources):
            removed.append({"suggestion": s, "reason": "diagnosi non nominata nel referto né nello storico"})
        else:
            kept.append(s)
    return kept, removed
