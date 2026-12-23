"""Document types LexiCare was not built for (discharge letters, visits, consultations, emergency
room reports): their heading names them. LexiCare's extraction stays in charge of radiology and
laboratory reports; this layer only corrects title, category, date and patient name when the
document says what it is. Measured on the synthetic set: LexiCare read a discharge letter's
heading as the patient name, took "Radiografia del torace" from the clinical course as its title
and the admission date as its date."""

from __future__ import annotations

import re
from typing import Optional

_DATE = r"(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})"
_HEADINGS: list[tuple[re.Pattern, str, Optional[str]]] = [      # by priority: the most specific first
    (re.compile(r"\blettera\s+di\s+dimissione\b", re.I), "dimissione", "Lettera di dimissione"),
    (re.compile(r"\b(?:scheda|relazione)\s+di\s+dimissione\b", re.I), "dimissione", "Lettera di dimissione"),
    (re.compile(r"\b(?:verbale|referto)\s+di\s+pronto\s+soccorso\b", re.I), "pronto_soccorso", "Verbale di pronto soccorso"),
    (re.compile(r"\bvisita\s+(?!del\b|di\b|in\b)([a-zà-ù]{5,})\b", re.I), "visita", "Visita {}"),
    (re.compile(r"\bconsulenza\s+([a-zà-ù]{5,})\b", re.I), "visita", "Consulenza {}"),
    (re.compile(r"\brelazione\s+clinica\b", re.I), "relazione", "Relazione clinica"),
    (re.compile(r"\bambulatorio\s+di\s+([a-zà-ù]{5,})\b", re.I), "visita", "Visita ambulatoriale di {}"),
]
# A heading that names the whole document wins even over LexiCare's "laboratory" (a discharge letter
# that mentions an "Emogasanalisi" was read as a lab report); the weaker ones do not, since a lab
# report can carry an "Ambulatorio di ..." line. Real reports: none of 105 lab and 3,115 radiology
# reports has any of these headings.
STRONG = {"dimissione", "pronto_soccorso"}
_ADMISSION = re.compile(r"ricover\w*\s+(?:dal|in\s+data)\s+" + _DATE + r"\s+al\s+" + _DATE, re.I)
_DISCHARGE_DATE = re.compile(r"data\s+(?:di\s+)?dimissione\s*:?\s*" + _DATE, re.I)

# A "name" holding one of these is a heading or an institution, not a person.
_NOT_A_NAME = re.compile(r"lettera|dimission|referto|visita|ecograf|radiolog|laborator|ambulator|azienda|ospedal|"
                         r"medicina|centro|diagnost|esame|paziente|reparto|clinica|unit[aà]|servizio|cardiolog|"
                         r"diabetolog|consulenza|pronto|soccorso", re.I)
_PATIENT_LINE = re.compile(r"(?:Paziente|Sig\.?(?:ra)?|Nominativo|Cognome\s+e\s+nome|Assistito)\s*:?\s*"
                           r"([A-ZÀ-Ý][A-Za-zÀ-ÿ']+(?:[ \t]+[A-ZÀ-Ý][A-Za-zÀ-ÿ']+){1,2})")


def heading_type(text: str) -> tuple[Optional[str], Optional[str]]:
    """(category, title) from the document's own heading (first 15 non-empty lines), or (None, None)."""
    lines = [l.strip() for l in text.split("\n") if l.strip()][:15]
    for rx, category, title in _HEADINGS:
        for line in lines:
            m = rx.search(line)
            if m:
                t = title.format(m.group(1).lower()) if "{}" in title else title
                return category, t[0].upper() + t[1:]
    return None, None


def admission_period(text: str) -> Optional[tuple[str, str]]:
    m = _ADMISSION.search(text)
    return (m.group(1), m.group(2)) if m else None


def discharge_date(text: str) -> Optional[str]:
    period = admission_period(text)
    if period:
        return period[1]
    m = _DISCHARGE_DATE.search(text)
    return m.group(1) if m else None


def valid_person_name(name: Optional[str]) -> Optional[str]:
    if not name or _NOT_A_NAME.search(name) or len(name.split()) < 2:
        return None
    return name


def patient_name_from_text(text: str) -> Optional[str]:
    for m in _PATIENT_LINE.finditer(text[:3000]):
        name = valid_person_name(" ".join(m.group(1).split()))
        if name:
            return name
    return None
