# tests/test_ner_pipeline.py
"""Tests for Italian clinical NER pipeline — entity extraction and negation detection."""

import pytest
from cmdoc.lexicare.ner_pipeline import extract_entities, detect_negations


class TestExtractEntities:
    """Test clinical entity extraction from Italian text."""

    def test_extracts_disease(self):
        text = "Il paziente presenta diabete mellito di tipo 2."
        entities = extract_entities(text)
        diseases = entities.get("diseases", [])
        assert len(diseases) > 0
        disease_texts = [d["text"].lower() for d in diseases]
        assert any("diabet" in t for t in disease_texts)

    def test_extracts_anemia(self):
        text = "Riscontrata anemia sideropenica lieve."
        entities = extract_entities(text)
        diseases = entities.get("diseases", [])
        assert len(diseases) > 0
        assert any("anemia" in d["text"].lower() for d in diseases)

    def test_extracts_medication(self):
        text = "In terapia con metformina 500mg e insulina."
        entities = extract_entities(text)
        medications = entities.get("medications", [])
        assert len(medications) > 0

    def test_extracts_body_parts(self):
        text = "Dolore al fegato e alla milza."
        entities = extract_entities(text)
        body_parts = entities.get("body_parts", [])
        assert len(body_parts) > 0

    def test_extracts_symptoms(self):
        text = "Il paziente lamenta cefalea intensa e febbre a 38.5."
        entities = extract_entities(text)
        symptoms = entities.get("symptoms", [])
        assert len(symptoms) > 0

    def test_negated_entity(self):
        text = "Non si evidenzia diabete."
        entities = extract_entities(text)
        diseases = entities.get("diseases", [])
        if len(diseases) > 0:
            # The disease should be marked as negated
            assert any(d.get("negated", False) for d in diseases)

    def test_empty_text(self):
        entities = extract_entities("")
        assert isinstance(entities, dict)
        for key in entities:
            assert isinstance(entities[key], list)

    def test_no_entities(self):
        text = "Documento generico senza contenuto clinico."
        entities = extract_entities(text)
        # Should return dict with empty or minimal lists
        assert isinstance(entities, dict)


class TestDetectNegations:
    """Test Italian negation span detection."""

    def test_non_si_evidenzia(self):
        text = "Non si evidenzia alcuna patologia."
        negations = detect_negations(text)
        assert len(negations) > 0

    def test_assenza_di(self):
        text = "Assenza di segni di infezione."
        negations = detect_negations(text)
        assert len(negations) > 0

    def test_senza_evidenza(self):
        text = "Senza evidenza di metastasi."
        negations = detect_negations(text)
        assert len(negations) > 0

    def test_no_negation(self):
        text = "Si evidenzia diabete mellito."
        negations = detect_negations(text)
        assert len(negations) == 0

    def test_nella_norma(self):
        text = "Valori nella norma."
        negations = detect_negations(text)
        assert len(negations) > 0
