"""Vital signs written in a document (Parametri vitali, LOINC 8716-3). Only labelled values are taken:
a bare "120/80" without its label could be anything."""

from __future__ import annotations

import re

_N = r"(\d{1,3}(?:[.,]\d{1,2})?)"
PATTERNS = [
    ("Pressione arteriosa", "mmHg",
     re.compile(r"\b(?:P\.?\s?A\.?|pressione\s+arteriosa|pressione)\s*(?:sistolica\s*/\s*diastolica)?\s*[:=]?\s*"
                r"(\d{2,3})\s*/\s*(\d{2,3})\s*(?:mm\s*Hg)?", re.I)),
    ("Frequenza cardiaca", "bpm",
     re.compile(r"\b(?:F\.?\s?C\.?|frequenza\s+cardiaca|polso)\s*[:=]?\s*(\d{2,3})\s*(?:bpm|b/min|battiti(?:/min)?|/min)?\b", re.I)),
    ("Saturazione O2", "%",
     re.compile(r"\b(?:SpO2|SpO₂|SatO2|Sat\.?\s?O2|saturazione(?:\s+(?:di\s+)?O2)?)\s*[:=]?\s*(\d{2,3})\s*%", re.I)),
    ("Temperatura corporea", "°C",
     re.compile(r"\b(?:temperatura(?:\s+corporea)?|T\.\s?C\.)\s*[:=]?\s*(3\d(?:[.,]\d)?)\s*°?\s*C?\b", re.I)),
    ("Peso", "kg", re.compile(r"\bpeso(?:\s+corporeo)?\s*[:=]?\s*" + _N + r"\s*kg\b", re.I)),
    ("Altezza", "cm", re.compile(r"\b(?:altezza|statura)\s*[:=]?\s*(\d(?:[.,]\d{1,2})?|\d{3})\s*(m|cm)\b", re.I)),
    ("BMI", "kg/m²", re.compile(r"\b(?:BMI|IMC)\s*[:=]?\s*(\d{2}(?:[.,]\d{1,2})?)\b", re.I)),
]


def extract_vitals(text: str) -> list[dict]:
    """[{name, value, unit, quote}] in text order; quote = the line holding the value."""
    found = []
    for line in text.split("\n"):
        for name, unit, rx in PATTERNS:
            for m in rx.finditer(line):
                if name == "Pressione arteriosa":
                    sys_, dia = int(m.group(1)), int(m.group(2))
                    if not (60 <= sys_ <= 260 and 30 <= dia <= 160 and sys_ > dia):
                        continue
                    value = f"{sys_}/{dia}"
                elif name == "Altezza":
                    v = float(m.group(1).replace(",", "."))
                    cm = v * 100 if m.group(2).lower() == "m" else v
                    if not 40 <= cm <= 230:
                        continue
                    value = f"{cm:.0f}"
                else:
                    value = m.group(1).replace(",", ".")
                    v = float(value)
                    ok = {"Frequenza cardiaca": (20, 250), "Saturazione O2": (50, 100), "Temperatura corporea": (30, 44),
                          "Peso": (1, 350), "BMI": (10, 80)}[name]
                    if not ok[0] <= v <= ok[1]:
                        continue
                found.append({"name": name, "value": value, "unit": unit, "quote": line.strip()})
    return found
