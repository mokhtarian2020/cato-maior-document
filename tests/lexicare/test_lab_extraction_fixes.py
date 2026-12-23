"""Four extraction defects found by the interface tests (AGENT_HANDOFF 3.000012), pinned here."""
from datetime import date, timedelta

import fitz
import pytest

from cmdoc.lexicare import clinical_values as cv
from cmdoc.lexicare import pdf_parser as p

ROWS = """LABORATORIO ANALISI
Paziente: Rossi Mario (14/03/1959)
Data di nascita: 14/03/1959
Nato il: 14/03/1959
Data referto: 12/01/2024
FUNZIONALITA RENALE
Creatinina 1,62 mg/dL 0,70 - 1,30
eGFR 51 mL/min > 60
Glicemia 90 mg/dL <= 110
Urea 38 mg/dL 15 - 50
"""


def _pdf(text: str) -> bytes:
    doc = fitz.open()
    doc.new_page().insert_textbox(fitz.Rect(48, 48, 547, 800), text, fontsize=10, fontname="cour")
    return doc.tobytes()


# (b) the same row was read twice ("CREATININA" by one pass, "Creatinina" by the other)
def test_a_row_is_read_once_with_the_reports_own_spelling():
    v = p.extract_laboratory_values(ROWS)
    assert [k for k in v if k.lower() == "creatinina"] == ["Creatinina"]
    assert [k for k in v if k.lower() == "urea"] == ["Urea"]
    assert v["Creatinina"]["value"] == "1,62" and v["Creatinina"]["abnormal"] is True


# (a) header dates were read as values (the day of the month)
def test_header_fields_and_dates_are_not_lab_values():
    keys = {k.lower() for k in p.extract_laboratory_values(ROWS)}
    assert not keys & {"data di nascita", "nato il", "data referto", "paziente"}


# (c) one-sided references were dropped, so values beyond them were never flagged
def test_one_sided_references_are_kept_and_judged():
    v = p.extract_laboratory_values(ROWS)
    egfr = v["eGFR"]
    assert egfr["reference"] == "> 60" and egfr["abnormal"] is True
    assert cv.range_status(51.0, cv.normalize_entry("eGFR", egfr)) == "sotto"
    assert v["Glicemia"]["reference"] == "<= 110" and v["Glicemia"]["abnormal"] is False
    assert p._normalize_reference("≥ 60") == ">= 60" and p._normalize_reference("≤5") == "<= 5"


# (d) dates after 2025 were rejected (fixed "<= 2025"), so reports got the upload date
def test_dates_are_bounded_by_today_not_by_a_fixed_year():
    today = date.today()
    assert p._plausible_date(20, 11, 2026, 1980)
    assert p._plausible_date(today.day, today.month, today.year, 1980)
    future = today + timedelta(days=3)
    assert not p._plausible_date(future.day, future.month, future.year, 1980)     # no future exams
    assert not p._plausible_date(31, 2, 2024, 1980)                               # not a real date
    assert not p._plausible_date(1, 1, 1979, 1980)
    assert p._plausible_date(1, 6, today.year, 1900)                               # a newborn this year


@pytest.mark.parametrize("header", [
    "Paziente: Rossi Mario   Nato Il: 14/03/1959   Data: 20/11/2026",     # documented one-line layout
    "Paziente: Rossi Mario   Nata il: 14/03/1959   Data: 20/11/2026",
])
def test_one_line_header_gives_name_birth_and_report_date(header):
    meta = p.extract_metadata(_pdf(f"LABORATORIO ANALISI\n{header}\nC.F.: RSSMRA59C14H501L\n\nFUNZIONALITA RENALE\n"
                                   "Creatinina 1,62 mg/dL 0,70 - 1,30\n"))
    assert meta["patient_name"] == "Rossi Mario"
    assert meta["birth_date"] == "14/03/1959"
    assert meta["report_date"] == "20/11/2026"


def test_a_note_after_the_last_row_is_not_its_reference():
    # seen on live (urine, 2019 and 2020): the sediment note followed the last row and was read as its range
    text = ("ESAME CHIMICO FISICO DELLE URINE\nProteine\n30 *\nmg/dl\n0 - 10\n"
            "Esterasi Leucocitaria\n75,0 *\nLeu/ul\nTappeto di Emazie - Rari Leucociti -\nfine referto\n")
    values = p.extract_laboratory_values(text)
    assert values["Proteine"]["reference"] == "0 - 10"
    assert values["Esterasi Leucocitaria"]["reference"] == ""
    assert values["Esterasi Leucocitaria"]["abnormal"] is True          # the laboratory's * is kept
