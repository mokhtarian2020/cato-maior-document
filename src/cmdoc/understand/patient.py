"""Same-patient check (PLAN §4.4): a summary never mixes two patients."""

from __future__ import annotations

import re
from typing import Optional

from ..extract import DocumentError

_CF = re.compile(r"^[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]$")


def normalize_cf(cf: Optional[str]) -> Optional[str]:
    if not cf:
        return None
    v = re.sub(r"\s+", "", cf).upper()
    return v if _CF.match(v) else None


def check_same_patient(doc_cfs: list[Optional[str]], patient_cf: Optional[str]) -> list[str]:
    """Per document: 'corrisponde' or 'non verificabile'. Raises DocumentError when a document
    names another patient (the message never contains a codice fiscale)."""
    expected = normalize_cf(patient_cf)
    found = [normalize_cf(c) for c in doc_cfs]
    if expected is None:
        distinct = {c for c in found if c}
        if len(distinct) > 1:
            raise DocumentError("I documenti appartengono a pazienti diversi (codici fiscali diversi).")
        expected = next(iter(distinct), None)
    out = []
    for n, c in enumerate(found, 1):
        if c is None:
            out.append("non verificabile")
        elif c != expected:
            raise DocumentError(f"Il documento {n} appartiene a un altro paziente (codice fiscale diverso).")
        else:
            out.append("corrisponde")
    return out
