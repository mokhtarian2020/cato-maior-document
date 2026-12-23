# backend/core/clinical_values.py
#
# Shared typed-value layer for clinical comparison.
#
# One vocabulary for every report category: laboratory analytes, radiology
# measurements, graded severities and present/absent findings all become the
# same envelope, so comparator.py has a single code path instead of one per
# specialty. Adding a new report type means teaching the extractor to emit
# these kinds — not writing new comparison logic.
#
# Pure functions, no DB and no model calls (same testability contract as
# core/crypto.py and core/anonymizer.py).

import re
from difflib import SequenceMatcher

KIND_NUMERIC = "numerico"
KIND_ORDINAL = "ordinale"
KIND_CATEGORICAL = "categoriale"
KIND_PRESENCE = "presenza"

KINDS = (KIND_NUMERIC, KIND_ORDINAL, KIND_CATEGORICAL, KIND_PRESENCE)

# Relative change below which a numeric parameter is considered stable.
NUMERIC_THRESHOLD = 0.20

# Italian severity words -> rank, used only to fill in a level the extractor
# did not provide explicitly. Deliberately small: the extractor is expected to
# send level/level_max itself for anything outside this common vocabulary.
_ORDINAL_WORDS = {
    "assente": 0, "assenza": 0, "negativo": 0, "nessuna": 0, "nella norma": 0,
    "minima": 1, "minimo": 1, "lieve": 1, "modesta": 1, "modesto": 1, "iniziale": 1,
    "moderata": 2, "moderato": 2, "media": 2, "medio": 2, "discreta": 2,
    "severa": 3, "severo": 3, "marcata": 3, "marcato": 3,
    "grave": 3, "importante": 3, "massiva": 3,
}
_ORDINAL_DEFAULT_MAX = 3

_PRESENT_WORDS = {"presente", "presenza", "positivo", "si", "sì", "true", "1"}
_ABSENT_WORDS = {"assente", "assenza", "negativo", "no", "false", "0"}

# Two verbatim findings this similar are treated as the same finding reworded,
# not as one disappearing and another appearing.
_FINDING_SAME_RATIO = 0.85


# Units that measure the same physical quantity, with their factor to a common
# base. Compound units (mg/dl, Leu/ul) are deliberately absent: they are
# concentrations, never interconvertible by a scalar, and are compared only
# against an identical unit.
_UNIT_FACTOR = {
    "mm": ("lunghezza", 1.0), "cm": ("lunghezza", 10.0), "m": ("lunghezza", 1000.0),
    "ml": ("volume", 1.0), "cc": ("volume", 1.0), "l": ("volume", 1000.0),
    "g": ("massa", 1.0), "mg": ("massa", 0.001), "kg": ("massa", 1000.0),
}

# Words that only describe how a label was written, not what was measured.
# Anatomical and dimensional terms are deliberately NOT stripped: merging
# "dl fegato" with "fegato trasverso" would compare two different diameters.
_LABEL_NOISE = {"il", "la", "lo", "i", "gli", "le", "un", "una", "di", "del",
                "della", "dei", "delle", "dello", "d"}


def _to_float(value):
    """Parse a clinical value strictly: Italian decimal comma and a trailing
    abnormality asterisk are accepted, anything else is not a number."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    token = str(value).strip().rstrip("*").strip().replace(",", ".")
    try:
        return float(token)
    except (TypeError, ValueError):
        return None


def _word(value) -> str:
    return str(value).strip().lower() if value is not None else ""


def _unit_key(unit: str) -> str:
    return re.sub(r"[^a-z0-9/%]", "", str(unit or "").lower())


def _convert(value: float, unit_from: str, unit_to: str):
    """Express `value` in `unit_to`, or None when that cannot be done safely."""
    a, b = _unit_key(unit_from), _unit_key(unit_to)
    if a == b or not a or not b:
        return value
    fa, fb = _UNIT_FACTOR.get(a), _UNIT_FACTOR.get(b)
    if not fa or not fb or fa[0] != fb[0]:
        return None  # different quantities (or unknown units): not comparable
    return value * fa[1] / fb[1]


def _parse_reference(reference):
    """Read a laboratory reference range. Returns (low, high) or None.

    Non-numeric references ("ASSENTE", "Tappeto di Emazie") yield None: they
    carry no scale, so no direction can be derived from them.
    """
    text = str(reference or "").strip()
    if not text:
        return None
    interval = re.match(r"^[<>]?\s*(-?\d+(?:[.,]\d+)?)\s*[-–]\s*(-?\d+(?:[.,]\d+)?)\s*$", text)
    if interval:
        low, high = (_to_float(interval.group(1)), _to_float(interval.group(2)))
        if low is not None and high is not None and low <= high:
            return (low, high)
        return None
    bound = re.match(r"^(<|<=|>|>=)\s*(-?\d+(?:[.,]\d+)?)$", text)
    if bound:
        limit = _to_float(bound.group(2))
        if limit is None:
            return None
        return (float("-inf"), limit) if bound.group(1).startswith("<") else (limit, float("inf"))
    return None


def range_status(value, entry: dict) -> str | None:
    """Where a value sits against the range printed in ITS OWN report: 'sotto', 'sopra', 'nel_riferimento';
    'fuori' when the laboratory marked it abnormal but printed no readable range; None when neither is
    known. Never an assumed normal range."""
    rng = _parse_reference(entry.get("reference"))
    if value is not None and rng:
        low, high = rng
        return "sotto" if value < low else "sopra" if value > high else "nel_riferimento"
    return "fuori" if entry.get("abnormal") is True else None


def reference_bounds(entry: dict) -> list | None:
    """[low, high] of the printed range, None for an open side (JSON has no infinity)."""
    rng = _parse_reference(entry.get("reference"))
    if not rng:
        return None
    return [None if rng[0] == float("-inf") else rng[0], None if rng[1] == float("inf") else rng[1]]


def _deviation(value: float, low: float, high: float) -> float:
    """How far outside the reference range a value sits (0 when inside)."""
    if value < low:
        return low - value
    if value > high:
        return value - high
    return 0.0


def label_key(name: str) -> str:
    """Match parameter names across reports despite formatting drift.

    Case, punctuation, filler words and word order are normalised — "dl lobo
    dx" and "DL, lobo dx" are the same parameter. Anatomical and dimensional
    words are preserved, so "dl fegato" never merges with "fegato trasverso".
    """
    tokens = re.sub(r"[^a-z0-9à-ÿ]+", " ", str(name).lower()).split()
    tokens = [t for t in tokens if t not in _LABEL_NOISE]
    return " ".join(sorted(tokens)) or str(name).strip().lower()


def normalize_entry(name: str, entry) -> dict:
    """Bring one extracted parameter into the common envelope.

    Accepts both the historical laboratory shape ({value, unit, reference,
    abnormal, ...}, no kind) and the typed shape emitted by the AI extractor.
    When `kind` is absent it is inferred, so the ~3k rows written before this
    module existed keep comparing exactly as they did.
    """
    if not isinstance(entry, dict):
        entry = {"value": entry}

    value = entry.get("value")
    kind = entry.get("kind")
    if kind not in KINDS:
        if _to_float(value) is not None:
            kind = KIND_NUMERIC
        elif _word(value) in _ORDINAL_WORDS:
            kind = KIND_ORDINAL
        else:
            kind = KIND_CATEGORICAL

    out = {
        "name": name,
        "kind": kind,
        "value": value,
        "unit": entry.get("unit") or "",
        "reference": entry.get("reference") or "",
        "abnormal": entry.get("abnormal"),
    }

    if kind == KIND_ORDINAL:
        level = entry.get("level")
        level_max = entry.get("level_max")
        if level is None:
            level = _ORDINAL_WORDS.get(_word(value))
        if level is None:
            # Graded in words we do not recognise: comparable only as a state.
            out["kind"] = KIND_CATEGORICAL
            return out
        out["level"] = float(level)
        out["level_max"] = float(level_max) if level_max else float(_ORDINAL_DEFAULT_MAX)
        if out["level_max"] <= 0:
            out["level_max"] = float(_ORDINAL_DEFAULT_MAX)

    return out


def _fmt(number: float) -> str:
    return f"{number:g}"


def _numeric_direction(prev: dict, new: dict, a: float, b: float):
    """Decide whether a numeric change is a worsening, and on what grounds.

    The sign of the change says nothing on its own: rising urine protein is a
    worsening, falling haemoglobin is too. Direction therefore comes from
    movement relative to the reference range wherever one exists, so no
    per-analyte knowledge is needed and no analyte is judged backwards.

    Returns (direction, basis) where direction may be None — a real change
    that carries no defensible direction is reported, not judged.
    """
    reference = _parse_reference(new.get("reference")) or _parse_reference(prev.get("reference"))
    if reference:
        dev_a, dev_b = _deviation(a, *reference), _deviation(b, *reference)
        if dev_b > dev_a:
            return "peggiorata", "riferimento"
        if dev_b < dev_a:
            return "migliorata", "riferimento"
        return None, "riferimento"  # moved, but stayed inside the range

    flag_a, flag_b = prev.get("abnormal"), new.get("abnormal")
    if isinstance(flag_a, bool) and isinstance(flag_b, bool) and flag_a != flag_b:
        return ("peggiorata" if flag_b else "migliorata"), "soglia"

    if prev.get("reference") or new.get("reference") or flag_a is not None:
        # The parameter has a normality concept we could not resolve
        # (e.g. reference "ASSENTE"): report the change, claim no direction.
        return None, "indeterminato"

    # A bare measurement with no notion of normal — typically an anatomical
    # dimension. Whether growing is bad depends entirely on what was measured:
    # a growing lesion is a worsening, a shrinking kidney is atrophy. The
    # magnitude is a fact and is reported; the direction is not ours to assert.
    return None, "misura"


def _compare_one(prev: dict, new: dict):
    """Compare one parameter. Returns a change dict, or None when the two
    values are equivalent or not comparable to each other."""
    kind = new["kind"] if new["kind"] == prev["kind"] else None
    if kind is None:
        return None  # the parameter changed shape between reports: no honest claim

    unit = new.get("unit") or prev.get("unit") or ""
    suffix = f" {unit}" if unit else ""

    if kind == KIND_NUMERIC:
        a, b = _to_float(prev["value"]), _to_float(new["value"])
        if a is None or b is None:
            return None

        # Express both in the newer report's unit, or decline: comparing
        # 14 cm against 140 mm as bare numbers reads as a 90% collapse.
        a = _convert(a, prev.get("unit"), new.get("unit"))
        if a is None:
            return None

        if a == 0:
            if b == 0:
                return None
            magnitude = 1.0
        else:
            pct = (b - a) / abs(a)
            if abs(pct) < NUMERIC_THRESHOLD:
                return None
            magnitude = abs(pct)

        direction, basis = _numeric_direction(prev, new, a, b)
        detail = f"{new['name']} da {_fmt(a)} a {_fmt(b)}{suffix}"
        if basis == "riferimento":
            ref = _parse_reference(new.get("reference")) or _parse_reference(prev.get("reference"))
            detail += f" (rif. {_fmt(ref[0])} - {_fmt(ref[1])})" if ref and abs(ref[0]) != float("inf") \
                      and abs(ref[1]) != float("inf") else ""
        return {
            "name": new["name"], "kind": kind, "magnitude": magnitude,
            "direction": direction, "basis": basis, "detail": detail,
        }

    if kind == KIND_ORDINAL:
        a = prev["level"] / prev["level_max"]
        b = new["level"] / new["level_max"]
        if a == b:
            return None
        return {
            "name": new["name"], "kind": kind, "magnitude": abs(b - a),
            "direction": "peggiorata" if b > a else "migliorata",
            "basis": "scala",
            "detail": f"{new['name']} da {prev['value']} a {new['value']}",
        }

    if kind == KIND_PRESENCE:
        a, b = _word(prev["value"]) in _PRESENT_WORDS, _word(new["value"]) in _PRESENT_WORDS
        if a == b:
            return None
        return {
            "name": new["name"], "kind": kind, "magnitude": 1.0,
            "direction": "peggiorata" if b else "migliorata",
            "basis": "presenza",
            "detail": (f"{new['name']} ora presente" if b
                       else f"{new['name']} non più presente"),
        }

    # Categorical: a change is worth reporting but carries no direction —
    # "velato" is not objectively worse than "limpido" without a scale.
    if _word(prev["value"]) == _word(new["value"]):
        return None
    return {
        "name": new["name"], "kind": KIND_CATEGORICAL, "magnitude": 0.0,
        "direction": None, "basis": "stato",
        "detail": f"{new['name']} da {prev['value']} a {new['value']}",
    }


def compare_values(previous_values: dict, new_values: dict) -> dict:
    """Compare two sets of extracted parameters.

    Returns {"comparable": int, "changes": [...]} with changes ranked so that
    numeric evidence always outranks a graded severity of equal magnitude:
    numbers are measured, severities are judged.
    """
    if not previous_values or not new_values:
        return {"comparable": 0, "changes": []}

    # Index the previous report by normalised label so formatting drift
    # ("dl lobo dx" vs "DL, lobo dx") does not silently skip a real change.
    # Ambiguous keys are dropped rather than guessed at: pairing the wrong two
    # parameters would fabricate a change, which is worse than missing one.
    previous_index = {}
    for name in previous_values:
        previous_index.setdefault(label_key(name), []).append(name)

    comparable = 0
    changes = []
    for name, raw_new in new_values.items():
        raw_prev = previous_values.get(name)
        if raw_prev is None:
            candidates = previous_index.get(label_key(name), [])
            if len(candidates) == 1:
                raw_prev = previous_values[candidates[0]]
        if raw_prev is None:
            continue
        prev = normalize_entry(name, raw_prev)
        new = normalize_entry(name, raw_new)
        if prev["kind"] != new["kind"]:
            continue
        comparable += 1
        change = _compare_one(prev, new)
        if change:
            changes.append(change)

    changes.sort(key=lambda c: (c["kind"] == KIND_NUMERIC, c["magnitude"]), reverse=True)
    return {"comparable": comparable, "changes": changes}


def _finding_key(text: str) -> str:
    return re.sub(r"[^a-z0-9à-ÿ ]", " ", str(text).lower()).strip()


def compare_findings(previous_findings, new_findings) -> dict:
    """Diff two lists of verbatim findings, tolerating rewording.

    Descriptive only: a newly described finding is not necessarily a
    worsening (radiology reports state normal findings verbatim too), so this
    never assigns a direction — it explains, or establishes stability.
    """
    prev = [f for f in (previous_findings or []) if str(f).strip()]
    new = [f for f in (new_findings or []) if str(f).strip()]
    if not prev or not new:
        return {"added": [], "removed": [], "comparable": False}

    prev_keys = [_finding_key(f) for f in prev]
    new_keys = [_finding_key(f) for f in new]

    def matched(key, pool):
        return any(SequenceMatcher(None, key, other).ratio() >= _FINDING_SAME_RATIO
                   for other in pool)

    added = [f for f, k in zip(new, new_keys) if not matched(k, prev_keys)]
    removed = [f for f, k in zip(prev, prev_keys) if not matched(k, new_keys)]
    return {"added": added, "removed": removed, "comparable": True}


def misurazioni_to_key_values(misurazioni) -> dict:
    """Convert the AI extractor's `misurazioni` list into the same dict shape
    laboratory values already use, so both land in clinical_facts.key_values
    and flow through one comparison path."""
    if not isinstance(misurazioni, list):
        return {}
    out = {}
    for item in misurazioni:
        if not isinstance(item, dict):
            continue
        name = str(item.get("sede") or item.get("nome") or "").strip()
        if not name or item.get("valore") is None:
            continue
        entry = {
            "value": item.get("valore"),
            "unit": item.get("unita") or "",
            "kind": item.get("tipo") if item.get("tipo") in KINDS else None,
        }
        if item.get("livello") is not None:
            entry["level"] = item.get("livello")
            entry["level_max"] = item.get("livello_max")
        out[name] = {k: v for k, v in entry.items() if v is not None}
    return out
