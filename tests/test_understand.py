"""Rule-based facts with their page, vital signs, same-patient check, pseudonymisation, quote location."""

import pytest

from cmdoc.extract import DocumentError, extract
from cmdoc.understand import understand
from cmdoc.understand.locate import locate, normalize
from cmdoc.understand.patient import check_same_patient
from cmdoc.understand.pseudonymize import Pseudonymizer
from cmdoc.understand.vitals import extract_vitals
from tests.fixtures import synthetic as s


def test_discharge_letter_facts_and_pages():
    f = understand(extract(s.discharge_pdf()))
    assert f.codice_fiscale == s.CF_ANNA
    vitals = {(x.text, x.details["valore"]) for x in f.facts if x.kind == "vital"}
    assert {("Pressione arteriosa", "150/90"), ("Frequenza cardiaca", "98"), ("Saturazione O2", "91"),
            ("Temperatura corporea", "37.8"), ("Peso", "78"), ("Altezza", "165")} <= vitals
    assert all(x.location and x.location.page == 1 for x in f.facts if x.kind == "vital")


def test_lab_values_from_cda_with_flags():
    f = understand(extract(s.lab_cda()))
    assert f.date == "05/05/2026" and f.codice_fiscale == s.CF_ANNA
    labs = {x.text.split(":")[0].lower(): x for x in f.facts if x.kind == "lab"}
    assert "glucosio" in labs and labs["glucosio"].details["valore"].replace(",", ".") == "142"
    assert labs["glucosio"].location is not None


def test_liver_size_judged_against_the_references():
    f = understand(extract(s.eco_txt()))
    liver = [x for x in f.facts if x.kind == "measure" and "riferimento" in x.details and x.details["misura_mm"] == "172"]
    assert liver and liver[0].details["esito"] == "sopra il riferimento"
    assert liver[0].location.locator.startswith("riga ")


def test_vitals_need_their_label():
    assert extract_vitals("Rapporto 120/80 nel testo") == []
    assert extract_vitals("P.A. 120/80 mmHg") == [{"name": "Pressione arteriosa", "value": "120/80", "unit": "mmHg",
                                                    "quote": "P.A. 120/80 mmHg"}]
    assert extract_vitals("PA 80/120") == []                    # diastolic above systolic: not a blood pressure


def test_same_patient_check():
    assert check_same_patient([s.CF_ANNA, None], s.CF_ANNA) == ["corrisponde", "non verificabile"]
    assert check_same_patient([s.CF_ANNA, s.CF_ANNA], None) == ["corrisponde", "corrisponde"]
    with pytest.raises(DocumentError, match="altro paziente") as e:
        check_same_patient([s.CF_ANNA, s.CF_MARIO], s.CF_ANNA)
    assert s.CF_MARIO not in str(e.value) and s.CF_ANNA not in str(e.value)
    with pytest.raises(DocumentError, match="pazienti diversi"):
        check_same_patient([s.CF_ANNA, s.CF_MARIO], None)


def test_pseudonymize_and_restore():
    p = Pseudonymizer(["PROVA ANNA"])
    text = f"Paziente: Prova Anna C.F. {s.CF_ANNA} Tel. 081 1234567. Via biliare principale 9 mm."
    out = p.apply(text)
    assert s.CF_ANNA not in out and "Prova Anna" not in out and "1234567" not in out
    assert "Via biliare principale 9 mm" in out                 # a clinical term, not an address
    assert p.restore(out) == text


def test_locate_tolerates_only_layout_changes():
    d = extract(s.discharge_pdf())
    assert locate("Diagnosi di dimissione:   polmonite comunitaria", d).page == 2
    assert locate("allergia alla penicillina (orticaria)", d).page == 1
    assert locate("allergia alla amoxicillina", d) is None
    assert normalize("L’esame «x»  –  ok") == "l'esame \"x\" - ok"


def test_discharge_letter_type_date_and_name():
    """LexiCare alone: title 'Radiografia Del Torace' (from the clinical course), patient name
    'Lettera Di Dimissione', admission date. The heading layer corrects all three."""
    f = understand(extract(s.discharge_pdf()))
    assert (f.title, f.category, f.date) == ("Lettera di dimissione", "dimissione", "10/03/2026")
    assert f.patient_name == "PROVA ANNA"
    assert f.lexicare["admission_period"] == ("02/03/2026", "10/03/2026")
    assert not [x for x in f.facts if x.kind == "finding"]          # the history is not an exam's findings


def test_a_discharge_heading_wins_over_a_lab_reading():
    """A plain-text discharge letter that mentions an Emogasanalisi was read by LexiCare as a lab report."""
    text = (f"OSPEDALE DI PROVA - U.O.C. GERIATRIA\nLETTERA DI DIMISSIONE\nPaziente: TEST MARIO    C.F. {s.CF_MARIO}\n"
            "Ricovero dal 03/03/2026 al 14/03/2026\nDecorso: emogasanalisi alla dimissione: pH 7,41, pCO2 52 mmHg, "
            "pO2 64 mmHg. Emogasanalisi di controllo.\nDiagnosi di dimissione: BPCO riacutizzata.\n")
    f = understand(extract(text.encode("utf-8")))
    assert (f.title, f.category, f.date) == ("Lettera di dimissione", "dimissione", "14/03/2026")


def test_visit_title_beats_the_clinic_line_above_it():
    f = understand(extract(s.cardio_docx()))
    assert (f.title, f.category) == ("Visita cardiologica", "visita")


def test_header_glued_to_first_sentence_no_longer_hides_the_size():
    f = understand(extract(s.eco_txt()))
    assert any(x.kind == "measure" and x.details["misura_mm"] == "172" for x in f.facts)
    findings = [x.text for x in f.facts if x.kind == "finding"]
    assert any("Fegato di dimensioni aumentate" in t for t in findings)
    assert not any("TEST MARIO" in t for t in findings)             # the name is de-identified


def test_laboratory_marks_follow_lexicare_lab_findings():
    """Starred by the laboratory, outside the printed range, a starred value the parser missed and the
    sediment: all marked, each with its line (LexiCare grounding.lab_findings)."""
    from cmdoc.understand import _lab_facts
    text = ("ESAME URINE\nProteine: 30 * mg/dl 0 - 10\nGlucosio: 85 mg/dl 70 - 110\nCreatinina: 2,1 mg/dl 0,5 - 1,2\n"
            "NEU 4,4 *\nSEDIMENTO: Tappeto di emazie - rari leucociti\n")
    values = {"Proteine": {"value": "30", "unit": "mg/dl", "reference": "0 - 10", "line_number": 2},
              "Glucosio": {"value": "85", "unit": "mg/dl", "reference": "70 - 110", "line_number": 3},
              "Creatinina": {"value": "2,1", "unit": "mg/dl", "reference": "0,5 - 1,2", "line_number": 4}}
    doc = extract(text.encode())
    facts = _lab_facts(doc, {"full_text": text, "laboratory_values": values, "report_category": "laboratory"})
    marked = {x.text.split(":")[0] for x in facts if x.details.get("fuori_riferimento") == "sì"}
    assert marked == {"Proteine", "Creatinina", "NEU", "Sedimento"}
    extra = {x.text.split(":")[0]: x for x in facts if x.text.split(":")[0] in ("NEU", "Sedimento")}
    assert extra["NEU"].quote == "NEU 4,4 *" and extra["NEU"].location is not None
    assert extra["Sedimento"].location is not None


def test_no_raw_text_reaches_the_ai_for_the_title():
    """SRS LX-FR-13: LexiCare's last-resort title guess sends raw lines to the model; off in cmdoc."""
    from cmdoc.lexicare import pdf_parser
    assert pdf_parser._infer_title_with_ai(f"Paziente: PROVA ANNA {s.CF_ANNA}\nreferto") is None


def test_quote_is_the_verbatim_part_when_lexicare_joined_lines_across_a_header():
    """LexiCare drops an all-capitals line and joins what is around it; the quote must still be text
    the document has, and contain the size."""
    from cmdoc.understand.locate import locate_part
    doc = extract("Referto\nECOGRAFIA TIROIDE\nTiroide in sede: lobo destro 15 mm in AP.\n".encode())
    quote, loc = locate_part("Referto Tiroide in sede: lobo destro 15 mm in AP.", doc, must="15 mm")
    assert quote == "Tiroide in sede: lobo destro 15 mm in AP." and loc.line == 3
    assert locate_part("Referto Tiroide in sede: lobo destro 15 mm in AP.", doc, must="22 mm") is None
