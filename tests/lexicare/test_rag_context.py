# tests/test_rag_context.py
"""Tests for the v2 history context (backend/core/rag_context.py) — pure functions, no DB/Ollama."""

from datetime import datetime

import pytest

from cmdoc.lexicare import rag_context as rc


# ── administrative text ────────────────────────────────────────────────
def test_strip_admin_removes_header_keeps_findings():
    text = ("ROSSI MARIO 01/01/1950\nREFERTO N. 2024000001\nCodice Fiscale: RSSMRA50A01F839X | Sesso: M\n"
            "Fegato di normali dimensioni. Colecisti alitiasica.\n"
            "Ombra cardiaca nei limiti. FIRMATO DA MEDICO RADIOLOGO Dr. Bianchi")
    out = rc.strip_admin(text)
    assert "ROSSI" not in out and "RSSMRA" not in out and "FIRMATO" not in out
    assert "Fegato di normali dimensioni. Colecisti alitiasica." in out
    assert "Ombra cardiaca nei limiti." in out          # finding before the signature on the same line


def test_has_clinical_content():
    assert not rc.has_clinical_content("PANICO BRUNO 14/03/1955\nREFERTO N. 2024000007\nDirettore Tecnico: Dott. X")
    assert rc.has_clinical_content("Ombra cardiaca nei limiti. FIRMATO DA MEDICO RADIOLOGO")


# ── current report text ────────────────────────────────────────────────
def test_deidentify_full_name_both_orders_and_cf():
    t = "COLAMEO SONIA 16/09/1970 ... la paziente Sonia Colameo ... CF CLMSNO70P56F839X"
    out = rc.deidentify(t, "COLAMEO SONIA")
    assert "COLAMEO" not in out.upper() and "SONIA" not in out.upper() and "CLMSNO70" not in out
    assert out.count("[paziente]") == 2 and "[CF]" in out


def test_deidentify_keeps_single_common_words():
    out = rc.deidentify("Presidio Via Felice Pirozzi", "ROMANO FELICE")
    assert "Felice" in out                               # a street name, not the patient


@pytest.mark.parametrize("layout", [
    "Quesito diagnostico: VARICOCELE Prestazioni TORACE [10189]\nNormale espansione.",
    "Quesito diagnostico:\nVARICOCELE\nPrestazioni\nTORACE [10189]\nNormale espansione.",   # PDF layout
    "Quesito diagnostico:\nVARICOCELE\nNormale espansione.",                                 # no Prestazioni
])
def test_remove_request_field_layouts(layout):
    out = rc.remove_request_field(layout)
    assert "VARICOCELE" not in out and "Normale espansione." in out


def test_remove_request_field():
    t = "Richiedente: X\nQuesito diagnostico: CALCOLOSI DELLA COLECISTI Prestazioni TORACE [10190]\nNormale espansione."
    out = rc.remove_request_field(t)
    assert "CALCOLOSI" not in out and "Prestazioni TORACE" in out and "Normale espansione." in out


@pytest.mark.parametrize("body, empty", [
    ("Radiologia\nTORACE CON PROIEZIONE L.L.\nReferto non eseguito", True),
    ("Radiologia\nMAMMOGRAFIA BILATERALE\nReferto vedi altro", True),
    ("Radiologia\nECOGRAFIA CUTE\nReferto", True),
    ("ARCATE DENTARIE\nReferto Assente 28. Carie coronale di 25.", False),   # short but real
    ("TORACE\nReferto Normale espansione dei campi polmonari.", False),
])
def test_is_empty_report(body, empty):
    assert rc.is_empty_report(body) is empty


def test_empty_report_result_is_never_no_anomalies():
    r = rc.empty_report_result()
    assert r["errore"] and r["messaggio"] and r["anomalie"] == []


# ── relevance gate ─────────────────────────────────────────────────────
@pytest.mark.parametrize("current, earlier, expected", [
    ("TC Torace", "Radiografia del torace", True),
    ("Ecografia Mammaria", "Mammografia Bilaterale", True),
    ("RX GINOCCHIO SINISTRO", "RX GINOCCHIO DESTRO", False),       # other side
    ("RX GINOCCHIO SINISTRO", "Risonanza Magnetica Ginocchio", True),  # side not stated → may be the same
    ("Radiografia del Torace", "Ecografia Tiroide", False),
    ("RX SPALLA DESTRA", "ECOGRAFIA SPALLA BILATERALE", True),
    ("RACHIDE LOMBO SACRALE", "RX COMPLETA DELLA COLONNA", True),
    ("RACHIDE CERVICALE", "ARCATE DENTARIE", False),
    ("ECO BACINO", "RX BACINO", False),                           # pelvic organs ≠ pelvic bone
    ("ANGIO TAC", "TC Torace", False),                            # region not determinable → same title only
    ("ANGIO TAC", "ANGIO TAC", True),
    ("Esame Chimico Fisico Delle Urine", "Urinocoltura", True),
])
def test_is_relevant(current, earlier, expected):
    assert rc.is_relevant(current, earlier) is expected


def test_select_reports_drops_unrelated_and_prefers_same_exam():
    d = datetime(2024, 1, 1)
    chunks = [
        {"report_key": "knee", "report_type": "RX GINOCCHIO DESTRO", "report_date": d, "similarity": 0.95},
        {"report_key": "ctA", "report_type": "TC Torace", "report_date": d, "similarity": 0.70},
        {"report_key": "rx", "report_type": "Radiografia del Torace", "report_date": d, "similarity": 0.90},
        {"report_key": "ctA", "report_type": "TC Torace", "report_date": d, "similarity": 0.80},
    ]
    assert rc.select_reports(chunks, "TC Torace") == ["ctA", "rx"]
    assert rc.select_reports(chunks, "Ecografia Tiroide") == []      # nothing relevant → no history


def test_report_text_dedupes_overlap_and_cuts_admin():
    chunks = [{"chunk_index": 1, "text": "Milza regolare. Reni in sede."},
              {"chunk_index": 0, "text": "REFERTO N. 1\nFegato regolare. Milza regolare."}]
    assert rc.report_text(chunks) == "Fegato regolare. Milza regolare. Reni in sede."


def test_compose_context_empty_when_no_blocks():
    assert rc.compose_context([], ["x"]) == ""


# ── computed trends ────────────────────────────────────────────────────
def test_measurement_trend_unambiguous_match():
    cur = "Cisti corticale a sin di 35 mm."
    earlier = [{"date": datetime(2023, 2, 2), "text": "Cisti corticale a sin di 21 mm."},
               {"date": datetime(2023, 8, 4), "text": "Cisti corticale a sin di 2,8 cm."}]
    lines = rc.measurement_trends(cur, earlier)
    assert lines == ["cisti rene sx: 21 mm (02/02/2023), 28 mm (04/08/2023) → 35 mm (referto attuale); "
                     "differenza dall'ultimo: +7 mm"]


def test_measurement_trend_skips_ambiguity_and_other_side():
    cur = "Cisti renale dx di 20 mm. Cisti renale dx di 12 mm."      # two on the same key → ambiguous
    assert rc.measurement_trends(cur, [{"date": None, "text": "Cisti renale dx di 18 mm."}]) == []
    cur2 = "Cisti renale dx di 20 mm."
    assert rc.measurement_trends(cur2, [{"date": None, "text": "Cisti renale sx di 18 mm."}]) == []


def test_measurement_needs_organ_and_single_size():
    assert rc.extract_measures("Nodulo di 7x6 mm al fegato.") == []
    assert rc.extract_measures("Cisti di 12 mm.") == []               # organ unknown → never matched


def test_lab_trends():
    cur = {"Glucosio": {"value": "145", "unit": "mg/dl", "abnormal": True},
           "Sodio": {"value": "140", "unit": "mmol/L", "abnormal": False}}
    earlier = [{"date": datetime(2024, 1, 10), "values": {"GLUCOSIO": {"value": "110", "unit": "mg/dl"}}}]
    assert rc.lab_trends(cur, earlier) == ["Glucosio: 110 mg/dl (10/01/2024) → 145 mg/dl (referto attuale)"]


def test_pipeline_default_is_v2_and_v1_selectable(monkeypatch):
    monkeypatch.delenv("RAG_PIPELINE", raising=False)
    assert rc.pipeline() == "v2"
    monkeypatch.setenv("RAG_PIPELINE", "v1")
    assert rc.pipeline() == "v1"


# ── wider matching and plausibility flag ───────────────────────────────
def test_organ_from_previous_sentence_and_title():
    m = rc.extract_measures("Reni in sede, di normali dimensioni. Cisti corticale a sin di 35 mm.")
    assert [x["key"] for x in m] == [("cisti", "rene", "sx")]
    m2 = rc.extract_measures("Presenza di nodulo di 9 mm a sinistra.", title="Ecografia Tiroide")
    assert [x["key"] for x in m2] == [("nodulo", "tiroide", "sx")]
    assert rc.extract_measures("Fegato e reni regolari. Cisti di 12 mm.") == []      # two organs before → no guess


def test_marked_change_flagged_only_when_fast_and_large():
    cur = "Cisti corticale a sin di 10 mm."
    now = datetime(2024, 3, 1)
    fast = rc.measurement_trends(cur, [{"date": datetime(2024, 2, 1), "text": "Cisti corticale a sin di 30 mm."}], now)
    slow = rc.measurement_trends(cur, [{"date": datetime(2023, 3, 1), "text": "Cisti corticale a sin di 30 mm."}], now)
    small = rc.measurement_trends(cur, [{"date": datetime(2024, 2, 1), "text": "Cisti corticale a sin di 9 mm."}], now)
    assert "variazione marcata in 29 giorni: da verificare" in fast[0]
    assert "da verificare" not in slow[0] and "da verificare" not in small[0]


def test_parse_date():
    assert rc.parse_date("05/02/2024") == datetime(2024, 2, 5) and rc.parse_date("x") is None


# ── one value per side in the same sentence ('lobo dx 140 mm, sn 105 mm') ──
def test_measures_per_side_in_one_sentence():
    a = ("Fegato di volume regolare. dl lobo dx 140 mm,\nsn 105 mm\nVie biliari non dilatate.\n"
         "Pancreas nella norma\nMilza di volume nella norma - dl 73 mm.")
    b = a.replace("140", "180").replace("105", "120")
    lines = rc.measurement_trends(b, [{"date": datetime(2024, 3, 25), "text": a, "title": "Ecografia Addome Completo"}],
                                  current_date=datetime(2025, 3, 25), title="Ecografia Addome Completo")
    assert lines[0].startswith("fegato – dl lobo dx: 140 mm (25/03/2024) → 180 mm")
    assert lines[1].startswith("fegato – dl lobo sn: 105 mm (25/03/2024) → 120 mm")
    assert lines[2].startswith("milza – dl: 73 mm")


def test_two_values_without_distinct_sides_are_refused():
    a = "Cisti renali di 17 e 15 mm."
    assert rc.measurement_trends(a.replace("17", "20"), [{"date": datetime(2024, 1, 1), "text": a}]) == []


# ── an organ's own size worded differently in the two reports ──
def test_organ_size_matched_across_different_wording():
    lines = rc.measurement_changes("Milza aumentata di volume (152mm).",
                                   [{"text": "Milza in sede, di forma e volume regolare (119mm)."}])
    assert [(c["label"], c["previous_mm"], c["mm"]) for c in lines] == [("milza", 119.0, 152.0)]


def test_organ_fallback_refuses_other_dimensions_and_ambiguity():
    # the earlier thickness is not the length
    lines = rc.measurement_changes("Milza aumentata (150 mm).", [{"text": "Milza di 110 mm. Milza: spessore 40 mm."}])
    assert [(c["previous_mm"], c["mm"]) for c in lines] == [(110.0, 150.0)]
    # two spleen lengths in the earlier report: which one? → no comparison
    assert rc.measurement_changes("Milza aumentata (150 mm).",
                                  [{"text": "Milza di 110 mm. Polo inferiore della milza a 115 mm."}]) == []
    # lesions never use the organ fallback
    assert rc.measurement_changes("Cisti epatica di 30 mm.", [{"text": "Formazione epatica di 12 mm."}]) == []
