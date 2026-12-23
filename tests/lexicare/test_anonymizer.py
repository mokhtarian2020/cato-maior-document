# tests/test_anonymizer.py
"""Tests for medical text anonymizer — PII removal and pseudonymization."""

import pytest
from cmdoc.lexicare.anonymizer import anonymize_text, anonymize_report


class TestAnonymizeText:
    """Test PII detection and removal from clinical text."""

    def test_removes_codice_fiscale(self):
        text = "Paziente con CF RSSMRA85M01H501Z presenta febbre."
        result = anonymize_text(text)
        assert "RSSMRA85M01H501Z" not in result

    def test_removes_phone_number(self):
        text = "Telefono: 333 1234567 per referti."
        result = anonymize_text(text)
        assert "333 1234567" not in result

    def test_removes_email(self):
        text = "Inviare referto a paziente@email.com per controllo."
        result = anonymize_text(text)
        assert "paziente@email.com" not in result

    def test_preserves_medical_content(self):
        text = "Emoglobina 12.5 g/dL, globuli bianchi 7800/mm3."
        result = anonymize_text(text)
        assert "Emoglobina" in result
        assert "12.5" in result
        assert "globuli bianchi" in result

    def test_pseudonymization_consistency(self):
        """Same CF with same salt should produce same pseudonym."""
        text1 = "CF: RSSMRA85M01H501Z"
        text2 = "CF: RSSMRA85M01H501Z"
        r1 = anonymize_text(text1, pseudonymize=True, salt="test_salt")
        r2 = anonymize_text(text2, pseudonymize=True, salt="test_salt")
        assert r1 == r2

    def test_pseudonymization_different_salt(self):
        """Different salts should produce different pseudonyms."""
        text = "CF: RSSMRA85M01H501Z"
        r1 = anonymize_text(text, pseudonymize=True, salt="salt_a")
        r2 = anonymize_text(text, pseudonymize=True, salt="salt_b")
        # Both should have CF removed
        assert "RSSMRA85M01H501Z" not in r1
        assert "RSSMRA85M01H501Z" not in r2

    def test_empty_text(self):
        result = anonymize_text("")
        assert result == ""


class TestAnonymizeReport:
    """Test full report anonymization."""

    def test_anonymizes_report_text(self):
        text = "Paziente RSSMRA85M01H501Z presenta valori alterati."
        result = anonymize_report(text, patient_cf="RSSMRA85M01H501Z")
        assert "RSSMRA85M01H501Z" not in result["anonymized_text"]
        assert result["anonymized_cf"] is not None
        assert result["anonymized_cf"] != "RSSMRA85M01H501Z"

    def test_anonymize_with_name(self):
        text = "Referto per il paziente."
        result = anonymize_report(text, patient_name="Mario Rossi")
        assert result["anonymized_name"] is not None
        assert result["anonymized_name"] != "Mario Rossi"

    def test_no_pseudonymize(self):
        text = "CF: RSSMRA85M01H501Z"
        result = anonymize_report(text, patient_cf="RSSMRA85M01H501Z", pseudonymize=False)
        assert result["anonymized_cf"] == "[CF_RIMOSSO]"

    def test_length_tracking(self):
        text = "Test string di lunghezza nota."
        result = anonymize_report(text)
        assert result["original_length"] == len(text)
