# backend/core/ner_pipeline.py
"""
Named Entity Recognition (NER) pipeline for Italian clinical text (OR2).

Extracts clinical entities: diseases, symptoms, medications, procedures,
and body parts. Includes Italian negation detection.
"""

import re
import logging
from typing import Optional

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Entity pattern definitions (Italian clinical)
# ──────────────────────────────────────────────

DISEASE_PATTERNS = [
    # Common disease mentions
    re.compile(r"\b(diabete\s*(?:mellito)?(?:\s+tipo\s+[12I]+)?)\b", re.IGNORECASE),
    re.compile(r"\b(ipertensione\s*(?:arteriosa)?)\b", re.IGNORECASE),
    re.compile(r"\b(insufficienza\s+(?:cardiaca|renale|epatica|respiratoria)(?:\s+\w+)?)\b", re.IGNORECASE),
    re.compile(r"\b(polmonite\s*(?:batterica|virale|interstiziale)?)\b", re.IGNORECASE),
    re.compile(r"\b(neoplasia\s*(?:maligna|benigna)?)\b", re.IGNORECASE),
    re.compile(r"\b(carcinoma\s*(?:\w+)?)\b", re.IGNORECASE),
    re.compile(r"\b(adenocarcinoma\s*(?:\w+)?)\b", re.IGNORECASE),
    re.compile(r"\b(anemia\s*(?:sideropenica|microcitica|macrocitica)?)\b", re.IGNORECASE),
    re.compile(r"\b(steatosi\s+epatica)\b", re.IGNORECASE),
    re.compile(r"\b(cirrosi\s*(?:epatica)?)\b", re.IGNORECASE),
    re.compile(r"\b(epilessia)\b", re.IGNORECASE),
    re.compile(r"\b(sclerosi\s+multipla)\b", re.IGNORECASE),
    re.compile(r"\b(morbo\s+di\s+\w+)\b", re.IGNORECASE),
    re.compile(r"\b(malattia\s+di\s+\w+)\b", re.IGNORECASE),
    re.compile(r"\b(ictus\s*(?:ischemico|emorragico)?)\b", re.IGNORECASE),
    re.compile(r"\b(infarto\s*(?:miocardico)?(?:\s+acuto)?)\b", re.IGNORECASE),
    re.compile(r"\b(embolia\s+polmonare)\b", re.IGNORECASE),
    re.compile(r"\b(trombosi\s*(?:venosa)?(?:\s+profonda)?)\b", re.IGNORECASE),
    re.compile(r"\b(ipotiroidismo|ipertiroidismo)\b", re.IGNORECASE),
    re.compile(r"\b(BPCO|broncopneumopatia)\b", re.IGNORECASE),
]

SYMPTOM_PATTERNS = [
    re.compile(r"\b(cefalea\s*(?:\w+)?)\b", re.IGNORECASE),
    re.compile(r"\b(dolore\s+\w+(?:\s+\w+)?)\b", re.IGNORECASE),
    re.compile(r"\b(dispnea\s*(?:da sforzo)?)\b", re.IGNORECASE),
    re.compile(r"\b(febbre)\b", re.IGNORECASE),
    re.compile(r"\b(nausea|vomito)\b", re.IGNORECASE),
    re.compile(r"\b(astenia)\b", re.IGNORECASE),
    re.compile(r"\b(edema\s*(?:\w+)?)\b", re.IGNORECASE),
    re.compile(r"\b(tosse\s*(?:secca|produttiva)?)\b", re.IGNORECASE),
    re.compile(r"\b(vertigini|capogiri)\b", re.IGNORECASE),
    re.compile(r"\b(tachicardia|bradicardia)\b", re.IGNORECASE),
    re.compile(r"\b(parestesie)\b", re.IGNORECASE),
    re.compile(r"\b(tremori?)\b", re.IGNORECASE),
]

MEDICATION_PATTERNS = [
    re.compile(r"\b(aspirina|acido\s+acetilsalicilico)\b", re.IGNORECASE),
    re.compile(r"\b(metformina)\b", re.IGNORECASE),
    re.compile(r"\b(insulina\s*(?:\w+)?)\b", re.IGNORECASE),
    re.compile(r"\b(enalapril|ramipril|lisinopril)\b", re.IGNORECASE),
    re.compile(r"\b(atorvastatina|simvastatina|rosuvastatina)\b", re.IGNORECASE),
    re.compile(r"\b(omeprazolo|pantoprazolo|lansoprazolo)\b", re.IGNORECASE),
    re.compile(r"\b(warfarin|coumadin)\b", re.IGNORECASE),
    re.compile(r"\b(amoxicillina|augmentin|ciprofloxacina|levofloxacina)\b", re.IGNORECASE),
    re.compile(r"\b(paracetamolo|ibuprofene|ketoprofene)\b", re.IGNORECASE),
    re.compile(r"\b(furosemide|idroclorotiazide)\b", re.IGNORECASE),
    re.compile(r"\b(levotiroxina|eutirox)\b", re.IGNORECASE),
    re.compile(r"\b(levetiracetam|carbamazepina|valproato)\b", re.IGNORECASE),
    # Generic drug dose pattern: drug name + dose
    re.compile(r"\b(\w+)\s+(\d+(?:,\d+)?)\s*(?:mg|mcg|g|ml|UI)\b", re.IGNORECASE),
]

PROCEDURE_PATTERNS = [
    re.compile(r"\b(biopsia\s*(?:\w+)?)\b", re.IGNORECASE),
    re.compile(r"\b(intervento\s+(?:chirurgico\s+)?(?:di\s+)?\w+)\b", re.IGNORECASE),
    re.compile(r"\b(trapianto\s+(?:di\s+)?\w+)\b", re.IGNORECASE),
    re.compile(r"\b(chemioterapia|radioterapia|immunoterapia)\b", re.IGNORECASE),
    re.compile(r"\b(dialisi)\b", re.IGNORECASE),
    re.compile(r"\b(endoscopia|colonscopia|gastroscopia)\b", re.IGNORECASE),
    re.compile(r"\b(angiografia|angioplastica)\b", re.IGNORECASE),
    re.compile(r"\b(artroscopia)\b", re.IGNORECASE),
]

BODY_PART_PATTERNS = [
    re.compile(r"\b(fegato|epatico)\b", re.IGNORECASE),
    re.compile(r"\b(rene|renale|reni)\b", re.IGNORECASE),
    re.compile(r"\b(cuore|cardiaco|miocardio)\b", re.IGNORECASE),
    re.compile(r"\b(polmone|polmonare|polmoni)\b", re.IGNORECASE),
    re.compile(r"\b(cervello|cerebrale|encefalo|encefalico)\b", re.IGNORECASE),
    re.compile(r"\b(tiroide|tiroideo|tiroidea)\b", re.IGNORECASE),
    re.compile(r"\b(pancreas|pancreatico)\b", re.IGNORECASE),
    re.compile(r"\b(milza|splenico)\b", re.IGNORECASE),
    re.compile(r"\b(stomaco|gastrico)\b", re.IGNORECASE),
    re.compile(r"\b(intestino|intestinale|colon)\b", re.IGNORECASE),
    re.compile(r"\b(prostata|prostatico)\b", re.IGNORECASE),
    re.compile(r"\b(mammella|mammario)\b", re.IGNORECASE),
    re.compile(r"\b(midollo\s+(?:osseo|spinale))\b", re.IGNORECASE),
]


# ──────────────────────────────────────────────
# Italian negation detection
# ──────────────────────────────────────────────

NEGATION_PATTERNS = [
    re.compile(r"(?:non\s+(?:si\s+)?(?:evidenzia|riscontra|rileva|osserva|presenta|dimostra))", re.IGNORECASE),
    re.compile(r"(?:assenza\s+di)", re.IGNORECASE),
    re.compile(r"(?:in\s+assenza\s+di)", re.IGNORECASE),
    re.compile(r"(?:senza\s+(?:segni\s+di|evidenza\s+di)?)", re.IGNORECASE),
    re.compile(r"(?:negat(?:ivo|iva)\s+per)", re.IGNORECASE),
    re.compile(r"(?:esclude|esclusa|escluso)", re.IGNORECASE),
    re.compile(r"(?:nega(?:to|ta)?)", re.IGNORECASE),
    re.compile(r"(?:nella\s+norma)", re.IGNORECASE),
]

# Window size (chars) for negation context
_NEG_WINDOW = 60


def _is_negated(text: str, match_start: int) -> bool:
    """Check if an entity match is negated by a preceding negation phrase."""
    window_start = max(0, match_start - _NEG_WINDOW)
    context = text[window_start:match_start].lower()
    return any(pat.search(context) for pat in NEGATION_PATTERNS)


def extract_entities(text: str) -> dict:
    """
    Extract named entities from Italian clinical text.

    Returns dict with keys: diseases, symptoms, medications, procedures, body_parts.
    Each value is a list of dicts with 'text', 'start', 'end', 'negated'.
    """
    entities = {
        "diseases": [],
        "symptoms": [],
        "medications": [],
        "procedures": [],
        "body_parts": [],
    }

    category_patterns = [
        ("diseases", DISEASE_PATTERNS),
        ("symptoms", SYMPTOM_PATTERNS),
        ("medications", MEDICATION_PATTERNS),
        ("procedures", PROCEDURE_PATTERNS),
        ("body_parts", BODY_PART_PATTERNS),
    ]

    seen_spans = set()

    for category, patterns in category_patterns:
        for pattern in patterns:
            for match in pattern.finditer(text):
                span = (match.start(), match.end())
                # Avoid duplicate spans
                if any(abs(span[0] - s[0]) < 5 and abs(span[1] - s[1]) < 5 for s in seen_spans):
                    continue
                seen_spans.add(span)

                entity_text = match.group(0).strip()
                negated = _is_negated(text, match.start())
                entities[category].append({
                    "text": entity_text,
                    "start": match.start(),
                    "end": match.end(),
                    "negated": negated,
                })

    return entities


def detect_negations(text: str) -> list[dict]:
    """
    Return all negation phrases found in the text with their positions.
    """
    results = []
    for pattern in NEGATION_PATTERNS:
        for match in pattern.finditer(text):
            results.append({
                "phrase": match.group(0),
                "start": match.start(),
                "end": match.end(),
            })
    return sorted(results, key=lambda x: x["start"])
