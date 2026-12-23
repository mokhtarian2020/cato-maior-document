# backend/core/anonymizer.py
"""
Anonymization engine for Italian medical reports (OR2).

Removes/replaces PII (Personal Identifiable Information) while preserving
clinical semantics. Supports pseudonymization for consistent CF replacement
across reports of the same patient.
"""

import hashlib
import re
import logging
from datetime import datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

# Italian Codice Fiscale pattern
CF_PATTERN = re.compile(r"[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]", re.IGNORECASE)

# Full name pattern: "Cognome Nome" or "Nome Cognome" in "Paziente:" context
# Repeated-word whitespace is deliberately [ \t]+ (not \s+): \s+ also matches
# newlines, which let this cross into the next line and swallow an adjacent
# capitalized label (e.g. "Mario Rossi\nCodice Fiscale" all being captured as
# the "name"). Capped at 3 extra words to bound the match to a real name.
NAME_PATTERNS = [
    re.compile(r"(?:Paziente|Patient|Nome|Cognome|Sig\.?(?:ra)?)\s*:?[ \t]*([A-Z][a-zà-ú]+(?:[ \t]+[A-Z][a-zà-ú]+){1,3})", re.IGNORECASE),
    re.compile(r"(?:Sig\.?|Sig\.?ra)[ \t]+([A-Z][a-zà-ú]+(?:[ \t]+[A-Z][a-zà-ú]+){1,3})", re.IGNORECASE),
]

# Date of birth patterns
DOB_PATTERNS = [
    re.compile(r"(?:nato|nata|data\s*(?:di)?\s*nascita|d\.?n\.?)\s*:?\s*(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4})", re.IGNORECASE),
]

# Address patterns
ADDRESS_PATTERNS = [
    re.compile(r"(?:Indirizzo|Via|Piazza|Corso|Viale|Largo|Vicolo)\s+[A-Za-zÀ-ú\s]+,?\s*\d{0,5}", re.IGNORECASE),
    re.compile(r"\d{5}\s+[A-Za-zÀ-ú\s]+\([A-Z]{2}\)", re.IGNORECASE),  # CAP + City (Province)
]

# Phone patterns
PHONE_PATTERN = re.compile(r"(?:Tel|Telefono|Cell|Cellulare)\s*:?\s*[\+\d\s\-/]{8,15}", re.IGNORECASE)

# Email pattern
EMAIL_PATTERN = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")

# Italian tax ID / IBAN
IBAN_PATTERN = re.compile(r"IT\d{2}[A-Z]\d{22}", re.IGNORECASE)


def _pseudonymize_cf(cf: str, salt: str = "lexicare") -> str:
    """
    Generate a consistent pseudonymized CF from real CF.
    Same input always produces same output (for linking across reports).
    """
    hashed = hashlib.sha256(f"{salt}:{cf.upper()}".encode()).hexdigest()[:16].upper()
    # Generate a valid-looking CF structure
    letters = "".join(c for c in hashed if c.isalpha())[:7]
    digits = "".join(c for c in hashed if c.isdigit())[:5]
    # Pad to ensure we have enough characters
    letters = (letters + "XXXXXX")[:7]
    digits = (digits + "00000")[:5]
    return f"{letters[:3]}{letters[3:6]}{digits[:2]}{letters[6]}{digits[2:4]}{letters[6]}{digits[4:]}X"


def _shift_date(date_str: str, shift_days: int = 30) -> str:
    """Shift a date forward by fixed number of days."""
    for fmt in ["%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"]:
        try:
            dt = datetime.strptime(date_str, fmt)
            shifted = dt + timedelta(days=shift_days)
            return shifted.strftime(fmt)
        except ValueError:
            continue
    return "[DATA RIMOSSA]"


def anonymize_text(
    text: str,
    pseudonymize: bool = True,
    shift_dates: bool = False,
    salt: str = "lexicare",
) -> str:
    """
    Anonymize Italian medical text by removing/replacing PII.

    Args:
        text: Raw clinical text
        pseudonymize: If True, generate consistent replacements (for linking).
                     If False, use generic placeholders.
        shift_dates: If True, shift dates by 30 days. If False, remove DOB only.
        salt: Salt for pseudonymization hash

    Returns:
        Anonymized text with clinical content preserved.
    """
    result = text

    # 1. Replace Codice Fiscale
    for match in CF_PATTERN.finditer(result):
        cf = match.group()
        if pseudonymize:
            replacement = _pseudonymize_cf(cf, salt)
        else:
            replacement = "[CF_RIMOSSO]"
        result = result.replace(cf, replacement)

    # 2. Replace patient names
    for pattern in NAME_PATTERNS:
        for match in pattern.finditer(result):
            name = match.group(1)
            if pseudonymize:
                hashed = hashlib.sha256(f"{salt}:{name}".encode()).hexdigest()[:8]
                replacement = f"Paziente_{hashed}"
            else:
                replacement = "[NOME RIMOSSO]"
            result = result.replace(name, replacement)

    # 3. Replace date of birth
    for pattern in DOB_PATTERNS:
        for match in pattern.finditer(result):
            dob = match.group(1)
            if shift_dates:
                replacement = _shift_date(dob)
            else:
                replacement = "[DATA_NASCITA_RIMOSSA]"
            result = result.replace(dob, replacement)

    # 4. Replace addresses
    for pattern in ADDRESS_PATTERNS:
        result = pattern.sub("[INDIRIZZO_RIMOSSO]", result)

    # 5. Replace phone numbers
    result = PHONE_PATTERN.sub("[TELEFONO_RIMOSSO]", result)

    # 6. Replace emails
    result = EMAIL_PATTERN.sub("[EMAIL_RIMOSSA]", result)

    # 7. Replace IBAN
    result = IBAN_PATTERN.sub("[IBAN_RIMOSSO]", result)

    return result


def anonymize_report(
    extracted_text: str,
    patient_cf: Optional[str] = None,
    patient_name: Optional[str] = None,
    pseudonymize: bool = True,
    salt: str = "lexicare",
) -> dict:
    """
    Anonymize a complete report, returning both anonymized text and metadata.
    """
    anon_text = anonymize_text(extracted_text, pseudonymize=pseudonymize, salt=salt)

    anon_cf = None
    if patient_cf:
        anon_cf = _pseudonymize_cf(patient_cf, salt) if pseudonymize else "[CF_RIMOSSO]"

    anon_name = None
    if patient_name:
        if pseudonymize:
            hashed = hashlib.sha256(f"{salt}:{patient_name}".encode()).hexdigest()[:8]
            anon_name = f"Paziente_{hashed}"
        else:
            anon_name = "[NOME RIMOSSO]"

    return {
        "anonymized_text": anon_text,
        "anonymized_cf": anon_cf,
        "anonymized_name": anon_name,
        "original_length": len(extracted_text),
        "anonymized_length": len(anon_text),
    }
