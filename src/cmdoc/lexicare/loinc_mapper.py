# backend/core/loinc_mapper.py
"""
Maps free-text Italian report titles to standardized LOINC codes.
LOINC identifies WHAT test was performed (the observation).

Matching strategy:
1. Exact alias match (case-insensitive)
2. Fuzzy substring match against aliases
3. None if no match found
"""

import json
import os
import re
import logging
from typing import Optional, Tuple
from functools import lru_cache

logger = logging.getLogger(__name__)

_DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
_LOINC_FILE = os.path.join(_DATA_DIR, "loinc_neuromed_subset.json")


@lru_cache(maxsize=1)
def _load_loinc_data() -> list[dict]:
    """Load LOINC subset from JSON file (cached)."""
    try:
        with open(_LOINC_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        logger.error(f"LOINC data file not found: {_LOINC_FILE}")
        return []


def _normalize(text: str) -> str:
    """Normalize text for comparison: lowercase, strip, collapse whitespace."""
    return re.sub(r"\s+", " ", text.strip().lower())


def map_title_to_loinc(report_type: str) -> Optional[Tuple[str, str]]:
    """
    Map a free-text report title to a LOINC code.

    Returns:
        (loinc_code, display_name) or None if no match.
    """
    if not report_type:
        return None

    data = _load_loinc_data()
    normalized = _normalize(report_type)

    # Pass 1: Exact alias match (case-insensitive)
    for entry in data:
        for alias in entry.get("aliases", []):
            if _normalize(alias) == normalized:
                return (entry["code"], entry["display"])

    # Pass 2: Check if normalized title contains any alias (or vice versa)
    best_match = None
    best_score = 0
    for entry in data:
        for alias in entry.get("aliases", []):
            norm_alias = _normalize(alias)
            # Full containment in either direction
            if norm_alias in normalized or normalized in norm_alias:
                score = len(norm_alias)  # prefer longer alias matches
                if score > best_score:
                    best_score = score
                    best_match = (entry["code"], entry["display"])

    if best_match:
        return best_match

    # Pass 3: Word overlap scoring
    query_words = set(normalized.split())
    best_match = None
    best_score = 0
    for entry in data:
        for alias in entry.get("aliases", []):
            alias_words = set(_normalize(alias).split())
            overlap = len(query_words & alias_words)
            if overlap >= 2 and overlap > best_score:
                best_score = overlap
                best_match = (entry["code"], entry["display"])

    return best_match


def get_loinc_class(loinc_code: str) -> Optional[str]:
    """
    Return the LOINC class for a given code.

    Classes: HEM/BC, CHEM, UA, COAG, RAD, PATH
    """
    if not loinc_code:
        return None

    data = _load_loinc_data()
    for entry in data:
        if entry["code"] == loinc_code:
            return entry.get("class")
    return None


# Title patterns for which the modality is known (musculoskeletal ultrasound)
# but the body region is never stated in the title itself — only these titles
# are eligible for the body-region fallback below. This gate is essential:
# without it, the keyword scan below would also run on CT/angio/other reports
# that happen to mention a body part in passing (e.g. a vascular-access site),
# producing a wrong modality+region match. Never widen this beyond titles
# actually verified to have this "region only in body" pattern.
_REGION_ONLY_IN_BODY_TITLES = (
    "ECO MUSCOLO TENDINEA", "ECOGRAFIA MUSCOLOTENDINEA", "ECOGRAFIA MUSCOLO-TENDINEA",
    "ECOGRAFIA MUSCOLARE", "ECOGRAFIA MUSCOLO TENDINEA",
)

# Anatomical signal for the titles above, verified against real reports: same
# title, different region per patient — e.g. "coscia sinistra", "sovraspinoso"
# /"cuffia dei rotatori" for the shoulder, "tendine d'Achille" for the ankle.
# Checked in order, most anatomically distinctive keywords first, so a
# shoulder-specific structure name is matched before a generic word. Each
# entry maps to a real, verified LOINC code — no laterality-specific
# matching, since this is only used to group same-region exams together, not
# to pick an exact view.
_BODY_REGION_KEYWORDS: list[tuple[tuple[str, ...], str, str]] = [
    (("sovraspinoso", "sottospinoso", "sottoscapolare", "cuffia dei rotatori",
      "capo lungo del bicipite", "trochite", "bsad", "spalla"), "24907-8", "Ecografia spalla"),
    (("menisco", "legamento crociato", "rotuleo", "quadricipite", "ginocchio"),
     "106262-9", "Ecografia ginocchio destro"),
    (("tendine d'achille", "tendine achilleo", "achilleo", "caviglia"),
     "80861-8", "US Lower extremity soft tissue"),
    (("coscia", "cosce", "gamba", "gambe", "polpaccio", "piede", "piedi",
      "anca", "femore prossimale"), "80861-8", "US Lower extremity soft tissue"),
    (("gomito",), "106322-1", "Ecografia gomito destro"),
    (("avambraccio", "braccio", "braccia", "polso", "polsi", "mano", "mani", "dito", "dita"),
     "80881-6", "US Upper extremity soft tissue"),
    (("collo",), "80858-4", "Ecografia collo tessuti molli"),
]


def infer_loinc_from_body_region(report_type: str, report_text: str) -> Optional[Tuple[str, str]]:
    """
    Fallback LOINC lookup for reports whose title names a modality but not a
    body region. Only applies to the small set of titles verified to follow
    this exact pattern (_REGION_ONLY_IN_BODY_TITLES) — for every other title,
    scanning the body for anatomical words would risk matching an incidental
    mention (e.g. a vascular-access site in an unrelated CT/angio report) and
    assigning a wrong modality+region code. Returns None if no known region
    keyword is found (never guesses).
    """
    if not report_text or not report_type:
        return None
    if _normalize(report_type) not in (_normalize(t) for t in _REGION_ONLY_IN_BODY_TITLES):
        return None
    normalized = _normalize(report_text)
    for keywords, code, display in _BODY_REGION_KEYWORDS:
        for kw in keywords:
            if kw in normalized:
                return (code, display)
    return None


def are_same_test(loinc_a: Optional[str], loinc_b: Optional[str]) -> bool:
    """
    Return True if two LOINC codes refer to the same test.
    This replaces fragile exact-title matching.
    """
    if not loinc_a or not loinc_b:
        return False
    return loinc_a == loinc_b


def get_display_name(loinc_code: str) -> Optional[str]:
    """Return the display name for a LOINC code."""
    if not loinc_code:
        return None
    data = _load_loinc_data()
    for entry in data:
        if entry["code"] == loinc_code:
            return entry["display"]
    return None
