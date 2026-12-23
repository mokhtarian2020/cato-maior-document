# backend/core/icd10_client.py
"""
LexiCare side of the ICD-10 coding service (spec: ICD10_Pipeline_Review.docx).

Division of responsibility (spec §1): LexiCare reads the report and decides
WHAT the findings are; the external service decides WHICH code each finding
takes. This module therefore never assigns a code itself. It:

  1. turns the AI's findings list into atomic, abnormal findings (§3.1, §3.4) —
     normal findings are filtered out here, never sent;
  2. sets category + district per finding so the service can pre-filter (§3.3);
  3. calls POST /v1/icd10 and validates the answer (§3.2, §3.5).

Privacy (§1, §10): only short decontextualised phrases leave LexiCare — never
the report text, the patient's name or CF. Clinical text is never logged.

Configuration (environment):
  ICD10_SERVICE_URL   base URL of the service, e.g. http://icd10:8080.
                      Unset/empty = feature disabled (reports get
                      icd10_status = 'non_configurato').
  ICD10_TIMEOUT_S     request timeout in seconds (default 30; the service's
                      p95 target is 20 s for 5 findings, §10.1).
"""

from __future__ import annotations

import logging
import os
import re
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

# Outcome of the coding step, stored on reports.icd10_status
STATUS_CODED = "codificato"
STATUS_NO_FINDINGS = "nessun_reperto"            # healthy report: service not called (§7)
STATUS_AI_UNAVAILABLE = "ai_non_disponibile"     # no findings because extraction failed, NOT because healthy
STATUS_NOT_CONFIGURED = "non_configurato"
STATUS_UNSUPPORTED_CATEGORY = "categoria_non_supportata"
STATUS_SERVICE_UNAVAILABLE = "servizio_non_disponibile"
STATUS_INVALID_RESPONSE = "risposta_non_valida"
# Lab report with out-of-range values only: not sent. An abnormal value is not a diagnosis, and Italian SDO
# coding rules (Accordo Stato-Regioni 2002/2010) and WHO ICD-10 Vol. 2 §4.5 code abnormal results only when the
# physician judges them clinically relevant. The values keep their high/low flag in the report view.
STATUS_LAB_VALUES_ONLY = "solo_valori_alterati"

KIND_FINDING = "reperto"
KIND_DIAGNOSIS = "diagnosi"

# Where a coded text comes from, shown to the doctor next to the code (every code still needs the doctor's confirmation).
ORIGIN_REPORT = "referto"   # written in the report (finding, or the specialist's conclusion)
ORIGIN_AI = "ai"            # MedGemma's own diagnostic assessment, not in the report

MAX_FINDINGS_PER_REQUEST = 20  # §3.1: the array holds 1 to 20 entries

# WHO ICD-10 code shape: letter, two digits, optional .digit(s). Anything else
# is not a code — never store or display it.
ICD10_CODE_RE = re.compile(r"^[A-Z][0-9]{2}(\.[0-9]{1,2})?$")


def normalize_code(code) -> Optional[str]:
    """Upper-cased, stripped code if it has the ICD-10 shape, else None."""
    if not isinstance(code, str):
        return None
    code = code.strip().upper()
    return code if ICD10_CODE_RE.match(code) else None


def service_url() -> str:
    return (os.getenv("ICD10_SERVICE_URL") or "").strip().rstrip("/")


def _timeout() -> float:
    try:
        return float(os.getenv("ICD10_TIMEOUT_S", "30"))
    except ValueError:
        return 30.0


# ──────────────────────────────────────────────
# Category (§3.3) — LexiCare's report_category → the service's enum
# ──────────────────────────────────────────────

_CATEGORY_MAP = {
    "laboratory": "laboratorio",
    "radiology": "radiologia",
    "pathology": "anatomia_patologica",
}


def service_category(report_category: Optional[str]) -> Optional[str]:
    """None for 'generic' reports: the service has no category for them, and
    guessing one would apply the wrong pre-filter."""
    return _CATEGORY_MAP.get(report_category or "")


# ──────────────────────────────────────────────
# District (§3.3) — keyed on category + district, per finding
# ──────────────────────────────────────────────

DISTRICT_GENERAL = "generale"  # disables the pre-filter — the safe answer when unsure

_LAB_DISTRICT_BY_LOINC_CLASS = {
    "HEM/BC": "ematologia",
    "UA": "urine",
    "CHEM": "biochimica_metabolica",
    "COAG": "coagulazione",
    # SERO deliberately absent: it mixes infectious (HIV, HCV) and immune
    # (ANA, IgG) tests, so no single district is right → generale.
}

# Checked in order; microbiology first so "urinocoltura" is not read as urine chemistry.
_LAB_DISTRICT_BY_TITLE = [
    ("microbiologia", re.compile(r"coltur|tampone|microbiolog|antibiogramm")),
    ("urine", re.compile(r"\burin|albuminuri|proteinuri")),
    ("coagulazione", re.compile(r"coagul|\binr\b|\bptt?\b|fibrinogen|d-?dimer")),
    ("ematologia", re.compile(r"emocromo|ematolog|formula leucocitaria")),
]

# Radiology anatomy vocabulary. Each pattern anchors at a word start so short
# stems do not fire inside unrelated words. Used both on the exam title (the
# request default) and on each finding (the per-finding override of §3.1).
_RADIOLOGY_DISTRICTS = [
    ("vascolare", re.compile(
        r"\b(tsa|tronchi sovra|sovra-?aortic|carotid|vertebral[ei] (?:dx|sx|destr|sinistr)|arteri|"
        r"venos|vene\b|giugular|vascolar|angio|aterom|ateroscler|femoral)")),
    ("torace", re.compile(
        r"\b(ecocardio|cardiac|cuore|torac|polmon|mediastin|pleur|ventricol[oi] (?:sinistr|destr)|"
        r"atrio|atrial|valvol|mitral|tricuspid|pericard|miocard|bronc)")),
    ("addome", re.compile(
        r"\b(addom|fegat|epatic|colecist|biliar|coledoc|pancrea|milz|splen|ren[ei]\b|renal|"
        r"surren|intestin|colon\b|stomac|gastric|peritone|ascit)")),
    ("pelvi", re.compile(
        r"\b(pelv|prostat|vescica\b|vescical|uter|ovai|ovaric|endometri|annessi|testicol|scrot)")),
    ("cranio", re.compile(
        r"\b(cranio|cranic|encefal|cerebr|cervellet|ipofis|sella turcica|\beeg\b)")),
    ("collo_tiroide", re.compile(
        r"\b(tiroid|paratiroid|collo\b|laterocervical|salivar|parotid|sottomandibol)")),
    ("mammella", re.compile(
        r"\b(mamm|ascell|bi-?rads)")),
    ("muscoloscheletrico", re.compile(
        r"\b(spalla|ginocch|anca\b|colonna|rachid|lombar|lombosacral|muscol|tendin|menisc|"
        r"legament|cuffia|piede|caviglia|polso|mano\b|gomito|osse[oa]|osteo|artros|articol|"
        r"cartilag|femore|tibia|omer[oa]|frattur|protrusion|ernia discale)")),
]


def _radiology_districts(text: str) -> set[str]:
    low = (text or "").lower()
    return {name for name, pattern in _RADIOLOGY_DISTRICTS if pattern.search(low)}


def report_district(category: str, report_type: str, loinc_class: Optional[str]) -> str:
    """Request-level default district (§3.1). Ambiguous → generale."""
    title = (report_type or "").lower()
    if category == "laboratorio":
        if loinc_class in _LAB_DISTRICT_BY_LOINC_CLASS:
            return _LAB_DISTRICT_BY_LOINC_CLASS[loinc_class]
        for name, pattern in _LAB_DISTRICT_BY_TITLE:
            if pattern.search(title):
                return name
        return DISTRICT_GENERAL
    if category == "anatomia_patologica":
        return "citologia" if re.search(r"citolog|pap.?test|agoaspir", title) else "istologia"
    if category == "radiologia":
        found = _radiology_districts(title)
        # A two-region report ("Ecocardiografia + Ecocolordoppler TSA") has no
        # single district; each finding gets its own below.
        return found.pop() if len(found) == 1 else DISTRICT_GENERAL
    return DISTRICT_GENERAL


def finding_district(category: str, finding_text: str, default: str) -> str:
    """Per-finding district (§3.1). Only radiology can mix body regions in one
    report; the override applies only when the finding names exactly one region."""
    if category != "radiologia":
        return default
    found = _radiology_districts(finding_text)
    return found.pop() if len(found) == 1 else default


# ──────────────────────────────────────────────
# Normal-finding filter (§3.4: "Normal findings are never sent")
# ──────────────────────────────────────────────
#
# The radiology/pathology prompts deliberately list normal findings too (the UI
# shows them), so they must be removed before coding. A finding is normal when
# it states normality — or only negates something — and nothing abnormal is
# left once the negated phrases are removed:
#   "Milza di volume ed ecostruttura nella norma"           → normal, dropped
#   "Non si apprezzano lesioni focali"                      → normal, dropped
#   "Ecostruttura disomogenea senza lesioni nodulari"       → abnormal, sent
#   "Ventricolo sinistro di normali dimensioni, ipocinesia" → abnormal, sent
# Anything not recognisably normal is sent: a finding the service cannot code
# costs nothing (empty codes), a dropped abnormal finding costs a code.

_NORMAL_MARKERS = re.compile(
    r"\b(nella norma|nei limiti|entro i limiti|normal[ei]|regolar[ei]|conservat[aoie]|"
    r"indenn[ei]|negativ[oaie]|fisiologic[oaie]|non patologic|alitiasic[aoie]|in sede)", re.IGNORECASE)

_NEGATED_PHRASE = re.compile(
    r"\b(assenza di|senza|privo di|priva di|esente da|né|"
    r"non (?:si )?(?:apprezza\w*|osserva\w*|rileva\w*|evidenzia\w*|documenta\w*)|"
    r"non (?:sono |è )?(?:apprezzabil\w*|evidenti|presenti|present[ei]))"
    r"(?:\s+[\wàèéìòù'-]+){1,4}", re.IGNORECASE)

_ABNORMAL_MARKERS = re.compile(
    r"\b(ipo|iper|aument|ridott|riduz|alterat|anomal|patologic|lesion|nodul|cist|calcol|calcific|"
    r"placc|stenos|steatos|disomogene|ispessi|dilata|ectasi|versament|ernia|frattur|neoplas|"
    r"tumor|carcinom|adenocarc|massa|formazion|aneurism|trombo|insufficien|ipertrof|atrofi|"
    r"degenerat|protrusion|edema|infiamm|flogos|positiv|elevat|fuori norma|displasi|"
    r"metasta|necros|fibros|ostruz|occlus|emorrag|infart|ischemi|enfisem|addensament|"
    # conditions named outright (cardiology, neurology, pathology): "Emicrania senza aura" is a
    # condition, not a normal finding with a negation (measured 2026-11-25: such findings were dropped)
    r"emicrani|cefale|sindrom|barrett|epiless|epilettif|parkinson|demenz|sclerosi|neuropat|radicolopat|"
    r"fibrillaz|flutter|blocco|emiblocc|tachicard|bradicard|extrasistol|ectopic|aritmi|scompens|"
    r"cardiopat|valvulopat|ipertens|diabet|anemi|adenom|polip|nevo|nevi\b|cheratos|gastrit|esofagit|"
    r"colecistit|appendicit|colit|linfom|melanom|leiomiom|miom|fibrom|lipom|iperplas|artros|tiroidit|"
    r"gozz|ictus|aneurism|tromb|frattur)",
    re.IGNORECASE)


# "non patologico" negates an abnormal stem in a single word; strip it like a negated phrase.
_NON_PATHOLOGIC = re.compile(r"\bnon patologic\w*", re.IGNORECASE)


def is_normal_finding(text: str) -> bool:
    if not text or not text.strip():
        return True
    remainder = _NON_PATHOLOGIC.sub(" ", _NEGATED_PHRASE.sub(" ", text))
    negated = remainder != text
    if not (_NORMAL_MARKERS.search(text) or negated):
        return False
    return not _ABNORMAL_MARKERS.search(remainder)


# ──────────────────────────────────────────────
# Request building
# ──────────────────────────────────────────────

# Atomic findings (§3.1: "one clinical observation each — splitting is LexiCare's
# responsibility"). The AI copies report sentences verbatim, and one sentence can
# hold two conditions ("Steatosi epatica e calcolosi della colecisti"); sent whole,
# it can receive only one code.
_HARD_SPLIT = re.compile(r";|(?<!\brif)\.\s+(?=[A-ZÀ-Ý])")   # not after "rif." ("rif. ASSENTE")
_SOFT_SPLIT = re.compile(r"(,\s+|\s+(?:e|ed)\s+)", re.IGNORECASE)   # captured: kept when not splitting


def _names_observation(part: str) -> bool:
    """An organ AND an abnormality: the part stands as a finding on its own."""
    return bool(_radiology_districts(part)) and bool(_ABNORMAL_MARKERS.search(part))


def split_compound(text: str) -> list[str]:
    """Split on ';' and sentence ends always. Split on ',', ' e ', ' ed ' only when
    the part after the separator names both an organ and an abnormality — so
    "Fegato aumentato di volume e a ecostruttura disomogenea" stays whole
    (its second part names no organ), while "Steatosi epatica e calcolosi della
    colecisti" becomes two findings."""
    parts = []
    for chunk in _HARD_SPLIT.split(text):
        chunk = chunk.strip(" .")
        if not chunk:
            continue
        tokens = _SOFT_SPLIT.split(chunk)          # [part, sep, part, sep, part, ...]
        current = tokens[0]
        for sep, piece in zip(tokens[1::2], tokens[2::2]):
            if len(current.split()) >= 2 and _names_observation(piece):
                parts.append(current.strip(" ,"))
                current = piece
            else:
                current += sep + piece
        parts.append(current.strip(" ,"))
    return [p for p in parts if p]


# ──────────────────────────────────────────────
# Coding phrase: what the service reads for each finding
# ──────────────────────────────────────────────
#
# The service codes a phrase that says WHAT is abnormal and HOW. The AI's
# findings often do not: "Proteine: 100 mg/dl (rif. 0 - 10)" names no sample
# and no direction, "Ecostruttura disomogenea senza lesioni nodulari" no organ.
# Measured on icd10-service v5 (2026-11-25): those get no code, while
# "Proteine nelle urine: valore elevato (100 mg/dl; rif. 0 - 10)" → R80 and
# "Fegato: ecostruttura disomogenea" → R93.2. The rewrite adds only facts read
# from the same report (its own value against its own range, the organ of the
# same sentence); it never adds a diagnosis.

_LAB_ITEM = re.compile(r"^\s*(?P<name>[^:()]{1,60}?)\s*:\s*(?P<value>[^()]*?)\s*(?:\(\s*rif\.?\s*(?P<ref>[^)]*)\))?\s*$",
                       re.IGNORECASE)
_ABSENT_REF = re.compile(r"^\s*(assent[ei]|negativ[oi]|assenza)\s*$", re.IGNORECASE)
# Dipstick names the service does not read as an abnormality on their own (v5: no code), said the clinical way.
_LAB_NAMES = {"esterasi leucocitaria": "Leucociti (esterasi leucocitaria)"}
_URINE_HEADING = re.compile(r"\burin|\bsedimento\b", re.IGNORECASE)
_HEADING_LINE = re.compile(r"^[^a-z]*[A-Z]{4,}[^a-z]*$")       # an all-capitals section title


def _sample_is_urine(name: str, report_text: str, district: str) -> bool:
    """Urine when the whole report is a urine exam, or when the nearest section title above the
    analyte's line in the report names urine (mixed panels: blood count then urine)."""
    if district == "urine":
        return True
    lines = (report_text or "").splitlines()
    key = name.lower()
    for i, line in enumerate(lines):
        if line.strip().lower().startswith(key):
            for above in reversed(lines[:i]):
                if _HEADING_LINE.match(above.strip()):
                    return bool(_URINE_HEADING.search(above))
            return False
    return False


def lab_phrase(text: str, values: Optional[dict], report_text: str = "", district: str = "") -> str:
    """'Proteine: 100 * mg/dl (rif. 0 - 10)' → 'Proteine nelle urine: valore elevato (100 mg/dl; rif. 0 - 10)'.
    The state comes from the value against the range printed in the same report; a finding that
    cannot be read that way is returned unchanged."""
    m = _LAB_ITEM.match(text or "")
    if not m:
        return text
    from . import clinical_values as cv              # local: keeps this module importable alone (cmdoc: was `from core`)
    name, shown, ref = m.group("name").strip(), m.group("value").replace("*", " ").strip(), (m.group("ref") or "").strip()
    entry = None
    for n, raw in (values or {}).items():
        if cv.label_key(n) == cv.label_key(name):
            entry = cv.normalize_entry(n, raw)
            break
    if entry is None:
        entry = cv.normalize_entry(name, {"value": shown.split(" ")[0] if shown else "", "reference": ref})
    ref = ref or str(entry.get("reference") or "")
    number = cv._to_float(str(entry.get("value") or "").replace("*", "").strip())
    if _ABSENT_REF.match(ref):
        state = ("presente" if (number is not None and number > 0) or
                 (number is None and cv._word(entry.get("value")) not in cv._ABSENT_WORDS) else None)
    else:
        state = {"sopra": "valore elevato", "sotto": "valore ridotto", "fuori": "valore alterato"}.get(
            cv.range_status(number, entry))
    if not state:
        return text
    sample = " nelle urine" if "urin" not in name.lower() and _sample_is_urine(name, report_text, district) else ""
    name = _LAB_NAMES.get(name.lower(), name)
    inside = "; ".join(x for x in (" ".join(shown.split()), f"rif. {ref}" if ref else "") if x)
    return f"{name}{sample}: {state}" + (f" ({inside})" if inside else "")


_ORGANS = [  # (name sent, pattern) — a finding matching any pattern already names its organ
    ("Fegato", r"fegat|epatic"), ("Milza", r"milz|splen"), ("Pancreas", r"pancrea"), ("Colecisti", r"colecist"),
    ("Vie biliari", r"vie biliari|coledoc|biliar"), ("Rene destro", r"rene (?:dx|destro)"),
    ("Rene sinistro", r"rene (?:sx|sinistro)"), ("Reni", r"\breni\b|renal"), ("Rene", r"\brene\b"),
    ("Vescica", r"vescic"), ("Utero", r"\buter|miometri|endometri"), ("Ovaio", r"ovai|ovaric"),
    ("Prostata", r"prostat"), ("Aorta", r"\baort"), ("Tiroide", r"tiroid"), ("Polmone", r"polmon"),
    ("Surrene", r"surren"), ("Stomaco", r"stomac|gastric"), ("Intestino", r"intestin|\bcolon\b|ansa|anse"),
]
_MEASURE_ONLY = re.compile(r"^(?=.*\d\s*(?:mm|cm)\b)[\w\s,./:-]*$", re.IGNORECASE)
_NEGATED_CLAUSE = re.compile(r"\s*,?\s*\b(?:senza|non|in assenza di|privo di|priva di)\b[^,.;]*?(?:\s+ma\b|(?=\s*(?:[,.;]|\bcon\b|$)))",
                             re.IGNORECASE)


def _names_organ(text: str) -> bool:
    return any(re.search(rx, text, re.IGNORECASE) for _, rx in _ORGANS)


def _organ_from_report(text: str, report_text: str) -> Optional[str]:
    """The organ named earlier in the same report sentence as the finding — or, when that sentence
    names none, in the sentence just before ("Fegato di volume regolare. Ecostruttura disomogenea…":
    the organ is the subject carried over)."""
    flat, needle = " ".join((report_text or "").split()), " ".join(text.split())[:40]
    at = flat.lower().find(needle.lower())
    if at <= 0:
        return None
    sentences = re.split(r"[.;]\s|\n", flat[max(0, at - 240):at])
    for before in (sentences[-1], sentences[-2] if len(sentences) > 1 else ""):
        hits = [(m.start(), name) for name, rx in _ORGANS for m in re.finditer(rx, before, re.IGNORECASE)]
        if hits:
            return max(hits)[1]
    return None


def imaging_phrase(text: str, report_text: str = "") -> str:
    """'Ecostruttura disomogenea senza lesioni nodulari. dl lobo dx 180 mm, sn 120 mm' (from
    'Fegato di volume regolare Ecostruttura…') → 'Fegato: Ecostruttura disomogenea (dl lobo dx 180 mm, sn 120 mm)'.
    Negated clauses are dropped (they made the service abstain), measurements kept in brackets."""
    main, measures = [], []
    for part in re.split(r"\.\s+", (text or "").strip().rstrip(".")):
        part = part.strip()
        if not part:
            continue
        if _MEASURE_ONLY.match(part) and not _ABNORMAL_MARKERS.search(part):
            measures.append(part)
            continue
        kept = _NEGATED_CLAUSE.sub(lambda m: "" if _ABNORMAL_MARKERS.search(m.group(0)) else m.group(0),
                                   part).strip(" ,")
        main.append(kept if kept and _ABNORMAL_MARKERS.search(kept) else part)
    if not main:
        return text
    phrase = ". ".join(main)
    if not _names_organ(phrase):
        organ = _organ_from_report(text, report_text)
        if organ:
            phrase = f"{organ}: {phrase}"
    return phrase + (f" ({'; '.join(measures)})" if measures else "")


_NUMERIC_NOISE = [   # (pattern, replacement): grading and measures that select no different code
    (re.compile(r"\s*\((?:FE|QTc?|PR|PAPs|gradiente|frequenza|FC)\b[^)]*\)", re.I), ""),
    (re.compile(r"\s+(?:a|di|fino a|pari a)\s+\d+(?:[.,]\d+)?\s*(?:bpm|ms|secondi|sec|mmHg)\b", re.I), ""),
    (re.compile(r",?\s*\bFE\s*\d+\s*%", re.I), ""),
    (re.compile(r",?\s*\(?\bG\s?[1-4]\b\)?", re.I), ""),
    (re.compile(r",?\s*\bGleason\s*\d\s*\+\s*\d(?:\s*=\s*\d+)?", re.I), ""),
    (re.compile(r",?\s*\bBreslow\s*[\d.,]+\s*mm", re.I), ""),
    (re.compile(r"\s*\((?:\d[\d.]*\s*/\s*24\s*h)\)", re.I), ""),
]


def _without_numeric_noise(text: str) -> str:
    out = text
    for rx, rep in _NUMERIC_NOISE:
        out = rx.sub(rep, out)
    out = re.sub(r"\s{2,}", " ", out).strip(" ,.")
    return out or text


def coding_phrase(text: str, category: str, *, values: Optional[dict] = None, report_text: str = "",
                  district: str = "") -> str:
    try:
        if category == "laboratorio":
            return lab_phrase(text, values, report_text, district)
        if category == "radiologia":
            return _without_numeric_noise(imaging_phrase(text, report_text))
        if category == "anatomia_patologica":
            return _without_numeric_noise(text)
    except Exception:                                  # never lose a finding over its wording
        logger.warning("ICD-10: riformulazione non riuscita, testo originale inviato")
    return text


def build_findings(anomalie: list, category: str, default_district: str, *,
                   values: Optional[dict] = None, report_text: str = "") -> list[dict]:
    """Atomic abnormal findings in the §3.1 shape, ids f1..fN.

    Compound sentences are split first (split_compound), then normal findings
    are dropped — so the normal half of "Milza nella norma; fegato steatosico"
    is not sent while the abnormal half is.

    kind is 'reperto': the anomalie list is the AI's extraction of what the report
    observes, and its prompts forbid diagnoses there (§3.4 — coding a reperto as a
    disease records a diagnosis no clinician made). Exception: pathology, whose
    findings are the pathologist's own diagnosis ('diagnosi'). The model's own
    'diagnosi' synthesis is never sent: it is the model's opinion, not a
    clinician's stated diagnosis.
    """
    findings, seen = [], set()
    texts = [part for raw in anomalie or [] for part in split_compound(" ".join(str(raw).split()))]
    for text in texts:
        key = text.lower()
        if not text or key in seen or is_normal_finding(text):
            continue
        seen.add(key)
        text = coding_phrase(text, category, values=values, report_text=report_text, district=default_district)
        findings.append({
            "id": f"f{len(findings) + 1}",
            "text": text,
            # A pathology report's findings are the pathologist's diagnosis (a clinician's, §3.4);
            # elsewhere the report observes and the service decides whether the text names a condition.
            "kind": KIND_DIAGNOSIS if category == "anatomia_patologica" else KIND_FINDING,
            "district": finding_district(category, text, default_district),
            "origin": ORIGIN_REPORT,
            "hypothesis": is_hypothesis(text),
        })
    return findings


# Diagnosis sentences (the "diagnosi" field: the specialist's conclusion copied from the report, or MedGemma's own
# assessment). Coded as proposals the doctor confirms; the source is shown. A hedged diagnosis ("compatibile con…")
# is coded and marked as a hypothesis; a negated one, a normal statement or a recommendation is not a diagnosis.
_DIAGNOSIS_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")
_HEDGE = re.compile(
    r"\b(compatibil|sospett|possibil|probabil|verosimil|suggestiv|suggerisc|ipotes|indicativ|potrebbe|"
    r"non (?:si )?esclud|dubbi|riferibil|da confermare|da valutare)", re.IGNORECASE)
_NOT_A_DIAGNOSIS = re.compile(
    r"^(?:non\b|nessun|assenza|in assenza|esclus|da escludere|si esclude|tutti i (?:parametri|valori)|"
    r"(?:il )?quadro (?:è )?(?:nella norma|regolare|normale))", re.IGNORECASE)
_RECOMMENDATION = re.compile(
    r"\b(si consiglia|si raccomanda|si suggerisce di|consigliat[oaie]|raccomandat[oaie]|follow-?up|"
    r"da (?:approfondire|monitorare|ricontrollare)|rivalutazion|ripetere)", re.IGNORECASE)


# A value or a comparison with an earlier report (LexiCare's own computed sentences, "… sopra il riferimento, in
# aumento rispetto al controllo precedente", "(fonte: Ecografia … del 18/11/2026)"): not a diagnosis.
_VALUE_STATEMENT = re.compile(
    r"\b(riferimento|rif\.|rispetto a[l ]|fonte:|controllo precedente)|\d{1,2}/\d{1,2}/\d{2,4}", re.IGNORECASE)
# Lead-in words around the condition: dropped from the text sent (the hypothesis flag keeps the doubt).
_LEAD_IN = re.compile(
    r"^(?:(?:quest[ie]|i|tali) (?:risultati|valori|reperti|dati|esami)\s+|(?:il )?quadro\s+)?"
    r"(?:suggerisc\w*|indica\w*|depon\w* per|(?:è |sono )?compatibil\w* con|(?:è |sono )?suggestiv\w* di|"
    r"(?:è |sono )?indicativ\w* di|fa(?:nno)? pensare a)?\s*"
    r"(?:(?:la |il |lo |l'|un |una |un'|uno )?(?:possibil\w*|probabil\w*|sospett\w*|verosimil\w*)\s+)?"
    r"(?:(?:di |la |il |lo |l'|un |una |un'|uno ))?", re.IGNORECASE)


# "Insufficienza renale cronica o un'altra condizione che …": the vague alternative is not coded.
_VAGUE_ALTERNATIVE = re.compile(r",?\s+(?:o|oppure|o comunque)\s+(?:un[a']?\s*)?altr[aoie]\b.*$", re.IGNORECASE)


def _condition_text(text: str) -> str:
    out = _LEAD_IN.sub("", text, count=1).strip(" ,.")
    out = _VAGUE_ALTERNATIVE.sub("", out).strip(" ,.")
    return out[:1].upper() + out[1:] if len(out) >= 4 else text


def is_hypothesis(text: str) -> bool:
    return bool(_HEDGE.search(text or ""))


def _words(text: str) -> list[str]:
    return re.findall(r"[a-zà-ÿ0-9]+", (text or "").lower())


def from_report(sentence: str, report_text: str) -> bool:
    """The sentence is written in the report (copied conclusion), not composed by the AI."""
    words, report = [w for w in _words(sentence) if len(w) > 3], _words(report_text)
    if not words or not report:
        return False
    if " ".join(_words(sentence)) in " ".join(report):
        return True
    vocab = set(report)
    return len(words) >= 3 and sum(w in vocab for w in words) / len(words) >= 0.9


def diagnosis_findings(diagnosi: str, category: str, default_district: str, *, report_text: str = "",
                       start: int = 0, skip: Optional[set] = None) -> list[dict]:
    """Diagnosis sentences in the §3.1 shape (kind 'diagnosi'), ids continuing after the findings."""
    out, seen = [], {t.lower() for t in (skip or set())}
    for raw in _DIAGNOSIS_SPLIT.split(diagnosi or ""):
        text = " ".join(raw.split()).strip(" .;:")
        if len(text) < 4 or text.lower() in seen:
            continue
        hedged = is_hypothesis(text)
        if ((_NOT_A_DIAGNOSIS.match(text) and not hedged) or _RECOMMENDATION.search(text)
                or _VALUE_STATEMENT.search(text) or is_normal_finding(text)):
            continue
        seen.add(text.lower())
        out.append({
            "id": f"f{start + len(out) + 1}",
            "text": _without_numeric_noise(_condition_text(text)),
            "kind": KIND_DIAGNOSIS,
            # a diagnosis drawn from lab values can be in any chapter (kidney, heart…), not only the sample's
            "district": DISTRICT_GENERAL if category == "laboratorio" else finding_district(category, text, default_district),
            "origin": ORIGIN_REPORT if from_report(text, report_text) else ORIGIN_AI,
            "hypothesis": hedged,
        })
    return out


# ──────────────────────────────────────────────
# Service call
# ──────────────────────────────────────────────

class ICD10ServiceError(Exception):
    """The service could not be used for this report. The message never
    contains clinical text, so it is safe to log."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status


def _post(url: str, payload: dict) -> dict:
    try:
        response = httpx.post(f"{url}/v1/icd10", json=payload, timeout=_timeout())
    except httpx.HTTPError as e:
        raise ICD10ServiceError(STATUS_SERVICE_UNAVAILABLE, f"connessione fallita: {type(e).__name__}")
    if response.status_code != 200:
        # 422/400 mean LexiCare sent something wrong; 503 means not ready. In
        # every case no code is used — never a guessed one (§3.5).
        status = STATUS_INVALID_RESPONSE if response.status_code in (400, 422) else STATUS_SERVICE_UNAVAILABLE
        raise ICD10ServiceError(status, f"HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError:
        raise ICD10ServiceError(STATUS_INVALID_RESPONSE, "risposta non JSON")


CODING_STATES = ("verificato", "proposto", "da_scegliere", "nessuno")
MAX_ALTERNATIVES = 5


def _manifestations(items) -> list[dict]:
    """Manifestation (*) codes offered with a cause (†) code: [{code, description, suggerito}]."""
    out = []
    for m in items if isinstance(items, list) else []:
        code = normalize_code(m.get("code")) if isinstance(m, dict) else None
        if code and all(code != x["code"] for x in out):
            out.append({"code": code, "description": m.get("description"), "suggerito": m.get("suggerito") is True})
    return out[:MAX_ALTERNATIVES]


def search_codes(query: str, limit: int = 10) -> Optional[list[dict]]:
    """Catalogue search for the doctor's correction → [{code, description}], or None
    when the service has no search (model engine). Raises ICD10ServiceError when the
    service is not reachable. The query is clinical text: never logged."""
    url = service_url()
    if not url:
        raise ICD10ServiceError(STATUS_NOT_CONFIGURED, "ICD10_SERVICE_URL non impostato")
    try:
        response = httpx.get(f"{url}/v1/icd10/search", params={"q": query[:200], "limit": limit}, timeout=_timeout())
    except httpx.HTTPError as e:
        raise ICD10ServiceError(STATUS_SERVICE_UNAVAILABLE, f"connessione fallita: {type(e).__name__}")
    if response.status_code in (404, 501):
        return None
    if response.status_code != 200:
        raise ICD10ServiceError(STATUS_SERVICE_UNAVAILABLE, f"HTTP {response.status_code}")
    out = []
    for r in (response.json() or {}).get("results") or []:
        code = normalize_code(r.get("code")) if isinstance(r, dict) else None
        if code:
            out.append({"code": code, "description": r.get("description"),
                        "manifestazioni": _manifestations(r.get("manifestazioni"))})
    return out


def _parse_response(body: dict, sent_ids: set[str]) -> tuple[dict, dict]:
    """Validate a 200 response → ({finding_id: code dict or None}, meta)."""
    if not isinstance(body, dict):
        raise ICD10ServiceError(STATUS_INVALID_RESPONSE, "corpo non valido")
    meta = body.get("meta") or {}
    # Without model_version a doctor's rejection cannot be attributed to the
    # adapter that produced it, and the feedback loop breaks (§3.2).
    if not isinstance(meta, dict) or not meta.get("model_version"):
        raise ICD10ServiceError(STATUS_INVALID_RESPONSE, "meta.model_version assente")

    codes_by_id: dict = {}
    for result in body.get("results") or []:
        if not isinstance(result, dict):
            continue
        fid = result.get("finding_id")
        if fid not in sent_ids:
            continue  # never attach a code to a finding we did not send
        chosen = None
        for c in result.get("codes") or []:
            code = normalize_code(c.get("code")) if isinstance(c, dict) else None
            if not code:
                logger.warning("ICD-10: codice malformato scartato per %s", fid)
                continue
            # v1 returns the etiology code only (§5.2); keep the first valid one.
            chosen = {
                "code": code,
                "description": c.get("description"),
                "confidence": c.get("confidence") if isinstance(c.get("confidence"), (int, float)) else None,
                "source": c.get("source"),
                "rank_in_candidates": c.get("rank_in_candidates") if isinstance(c.get("rank_in_candidates"), int) else None,
                "manifestations": _manifestations(c.get("manifestazioni")),
            }
            break
        # Retrieval engine: how sure (status), why (evidence) and what else to offer (alternatives).
        alternatives = []
        for a in result.get("alternatives") or []:
            code = normalize_code(a.get("code")) if isinstance(a, dict) else None
            if code and code != (chosen or {}).get("code") and all(code != x["code"] for x in alternatives):
                alternatives.append({"code": code, "description": a.get("description"),
                                     "suggerito": a.get("suggerito") is True,
                                     "manifestazioni": _manifestations(a.get("manifestazioni"))})
        status = result.get("status") if result.get("status") in CODING_STATES else None
        names = result.get("nomina_condizione")
        extra = {"status": status, "alternatives": alternatives[:MAX_ALTERNATIVES],
                 "names_condition": names if isinstance(names, bool) else None,
                 "evidence": result.get("evidence")[:500] if isinstance(result.get("evidence"), str) else None}
        if chosen:
            chosen.update(extra)
        elif status or alternatives:
            chosen = {"code": None, "description": None, "confidence": None, "source": None,
                      "rank_in_candidates": None, **extra}
        codes_by_id[fid] = chosen
    return codes_by_id, meta


def code_findings(*, findings: list[dict], exam_type: str, loinc_code: Optional[str],
                  category: str, district: str) -> tuple[list[dict], dict]:
    """Send findings to the service (in batches of 20) → (rows, meta).

    Every sent finding comes back as a row; `code` is None when the service
    returned an empty codes array for it — a valid answer, not an error (§3.2).
    Raises ICD10ServiceError when the service is not configured or not usable.
    """
    url = service_url()
    if not url:
        raise ICD10ServiceError(STATUS_NOT_CONFIGURED, "ICD10_SERVICE_URL non impostato")

    rows, meta = [], {}
    for start in range(0, len(findings), MAX_FINDINGS_PER_REQUEST):
        batch = findings[start:start + MAX_FINDINGS_PER_REQUEST]
        payload = {
            "exam_type": exam_type,
            "loinc_code": loinc_code,
            "category": category,
            "district": district,
            # only the §3.1 fields: origin and hypothesis are LexiCare's, stored with the answer
            "findings": [{k: f[k] for k in ("id", "text", "kind", "district")} for f in batch],
        }
        codes_by_id, meta = _parse_response(_post(url, payload), {f["id"] for f in batch})
        for f in batch:
            rows.append({**f, "category": category, "result": codes_by_id.get(f["id"])})

    logger.info(
        "ICD-10: %d reperti inviati, %d codificati (model_version=%s)",
        len(rows), sum(1 for r in rows if (r["result"] or {}).get("code")), meta.get("model_version"),
    )
    return rows, meta
