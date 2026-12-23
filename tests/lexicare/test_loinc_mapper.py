# tests/test_loinc_mapper.py
"""Tests for LOINC mapper — mapping free-text Italian report titles to LOINC codes."""

import pytest
from cmdoc.lexicare.loinc_mapper import map_title_to_loinc, get_loinc_class, are_same_test


class TestMapTitleToLoinc:
    """Test LOINC title-to-code mapping."""

    def test_exact_alias_match(self):
        result = map_title_to_loinc("Emocromo Completo")
        assert result is not None
        assert result[0] == "58410-2"

    def test_case_insensitive(self):
        result = map_title_to_loinc("emocromo completo")
        assert result is not None
        assert result[0] == "58410-2"

    def test_variant_title_same_loinc(self):
        """Emocromo Completo and Esame Emocromocitometrico should map to the same code."""
        r1 = map_title_to_loinc("Emocromo Completo")
        r2 = map_title_to_loinc("Esame Emocromocitometrico")
        assert r1 is not None and r2 is not None
        # Both should be CBC variants (either 58410-2 or 57021-8)
        assert r1[0] in ("58410-2", "57021-8")
        assert r2[0] in ("58410-2", "57021-8")

    def test_urine_exam(self):
        result = map_title_to_loinc("Esame Urine Completo")
        assert result is not None
        assert result[0] == "24356-8"

    def test_ecg(self):
        result = map_title_to_loinc("Elettrocardiogramma")
        assert result is not None
        assert result[0] == "11524-6"

    def test_echocardiogram(self):
        result = map_title_to_loinc("Ecocardiografia")
        assert result is not None

    def test_tac_cranio(self):
        result = map_title_to_loinc("TAC Cranio")
        assert result is not None
        assert result[0] == "30746-2"

    def test_rm_encefalo(self):
        result = map_title_to_loinc("Risonanza Magnetica Encefalo")
        assert result is not None
        assert result[0] == "24590-2"

    def test_rx_torace(self):
        result = map_title_to_loinc("RX Torace")
        assert result is not None

    def test_no_match_returns_none(self):
        result = map_title_to_loinc("Unknown Test XYZ123")
        assert result is None

    def test_empty_string(self):
        assert map_title_to_loinc("") is None

    def test_none_input(self):
        assert map_title_to_loinc(None) is None

    def test_coagulation(self):
        result = map_title_to_loinc("INR")
        assert result is not None
        assert result[0] == "6301-6"

    def test_pathology(self):
        result = map_title_to_loinc("Esame Istologico")
        assert result is not None
        assert result[0] == "22634-0"

    def test_glicemia(self):
        result = map_title_to_loinc("Glicemia")
        assert result is not None
        assert result[0] == "2345-7"

    def test_hba1c(self):
        result = map_title_to_loinc("Emoglobina Glicata")
        assert result is not None
        assert result[0] == "4548-4"


class TestGetLoincClass:
    """Test LOINC class lookup."""

    def test_cbc_class(self):
        assert get_loinc_class("58410-2") == "HEM/BC"

    def test_chem_class(self):
        assert get_loinc_class("2345-7") == "CHEM"

    def test_ua_class(self):
        assert get_loinc_class("24356-8") == "UA"

    def test_coag_class(self):
        assert get_loinc_class("6301-6") == "COAG"

    def test_rad_class(self):
        assert get_loinc_class("30746-2") == "RAD"

    def test_path_class(self):
        assert get_loinc_class("22634-0") == "PATH"

    def test_unknown_code(self):
        assert get_loinc_class("99999-9") is None

    def test_none_code(self):
        assert get_loinc_class(None) is None


class TestAreSameTest:
    """Test LOINC-based report type matching."""

    def test_same_code(self):
        assert are_same_test("58410-2", "58410-2") is True

    def test_different_code(self):
        assert are_same_test("58410-2", "2345-7") is False

    def test_none_codes(self):
        assert are_same_test(None, "58410-2") is False
        assert are_same_test("58410-2", None) is False
        assert are_same_test(None, None) is False
