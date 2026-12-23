"""The same report under another file (PLAN §1.1, understand/identity.py).

Only identical content is dropped (same file, same words). CDA versions of one report are both kept,
the lower one marked replaced; everything only likely gets a warning.
"""

from cmdoc.extract import extract
from cmdoc.pipeline import summarize
from cmdoc.summarize.render import render_html
from cmdoc.understand.identity import document_identity, similarity
from tests.fixtures import synthetic as s


def _txt(lines):
    return "\n".join(lines).encode("utf-8")


def _round(*files, prev=None):
    return summarize(list(files), patient_cf=s.CF_ANNA, llm=None, previous_summary=prev)


def _warn(summary, text):
    return [w for w in summary.warnings if text in w]


def test_same_words_in_another_format_with_a_print_stamp_have_the_same_text_hash():
    a = document_identity(extract(s.cardio_docx()))
    b = document_identity(extract(_txt(["Stampato il 18/12/2026 10:32"] + s.CARDIO_LINES + ["Pagina 1 di 1"])))
    assert a.text_hash and a.text_hash == b.text_hash and similarity(a.fingerprint, b.fingerprint) > 0.9


def test_same_report_in_another_file_is_skipped():
    first = _round(("visita.docx", s.cardio_docx()))
    upd = _round(("visita.txt", _txt(["Copia conforme all'originale"] + s.CARDIO_LINES)), prev=first)
    assert len(upd.documents) == 1 and _warn(upd, "stesso testo del Documento 1 in un altro file: ignorato")
    assert not any(i.new for x in upd.sections for i in x.items)


def test_a_corrected_report_is_kept_with_a_warning_never_skipped():
    corrected = [line.replace("Ramipril 5 mg", "Ramipril 10 mg") for line in s.CARDIO_LINES]
    assert corrected != s.CARDIO_LINES
    first = _round(("visita.docx", s.cardio_docx()))
    upd = _round(("rettifica.txt", _txt(corrected)), prev=first)
    assert len(upd.documents) == 2
    w = _warn(upd, "stessa data e testo simile al Documento 1")
    assert w and "verificare" in w[0]


def test_a_newer_cda_version_replaces_the_old_one_and_a_late_older_one_is_kept_marked():
    v1 = s.lab_cda(series="REF1", version=1)
    v2 = s.lab_cda(series="REF1", version=2, glucose="160")
    upd = _round(("v2.xml", v2), prev=_round(("v1.xml", v1)))
    assert [d.document_id for d in upd.documents] == ["D1", "D2"] and upd.documents[0].replaced_by == "D2"
    assert _warn(upd, "Documento 1: sostituito da una versione più recente (Documento 2)")
    html = render_html(upd)
    assert "(sostituito dal Doc. 2)" in html and "(versione sostituita)" in html
    glucose = [i.details["valore"] for i in upd.sections[5].items if i.details.get("analita") == "Glucosio"]
    assert sorted(glucose) == ["142", "160"]                              # the old value stays, marked

    late = _round(("v1-late.xml", s.lab_cda(series="REF1", version=1, glucose="150")), prev=upd)
    assert len(late.documents) == 3 and late.documents[2].replaced_by == "D2"
    assert _warn(late, "Documento 3: sostituito da una versione più recente (Documento 2)")


def test_rplc_to_another_series_is_only_a_warning():
    """78 of 89 real RPLC links to another series join another date or exam: never marked replaced."""
    upd = _round(("new.xml", s.lab_cda(series="REF9", version=1, glucose="160", replaces="REF1")),
                 prev=_round(("old.xml", s.lab_cda(series="REF1", version=1))))
    assert upd.documents[0].replaced_by is None and len(upd.documents) == 2
    assert _warn(upd, "Documento 2: dichiara di sostituire il Documento 1")


def test_same_cda_version_with_other_values_is_kept_with_a_warning():
    """The one real pair sharing (setId, version) was 0.98 similar but had different facts."""
    upd = _round(("b.xml", s.lab_cda(series="REF1", version=1, glucose="199")),
                 prev=_round(("a.xml", s.lab_cda(series="REF1", version=1))))
    assert len(upd.documents) == 2 and _warn(upd, "stesso identificativo e versione CDA del Documento 1, ma testo diverso")


def test_different_cda_series_on_the_same_day_are_different_reports_without_warning():
    upd = _round(("b.xml", s.lab_cda(series="REF2", version=1, glucose="143")),
                 prev=_round(("a.xml", s.lab_cda(series="REF1", version=1))))
    assert len(upd.documents) == 2 and not _warn(upd, "testo simile")


def test_similar_reports_on_different_dates_get_no_warning():
    upd = _round(("b.xml", s.lab_cda(when="20270110083000+0100", glucose="150")), prev=_round(("a.xml", s.lab_cda())))
    assert len(upd.documents) == 2 and not _warn(upd, "testo simile")


def test_pdf_with_an_embedded_cda_gives_its_identity_and_the_same_text():
    lines = ["REFERTO DI LABORATORIO", "Glucosio 142 mg/dL (70 - 110)"]
    with_cda = extract(s.pdf_with_embedded_cda(s.lab_cda(series="REF7", version=3), lines))
    plain = extract(s.pdf_with_embedded_cda(b"", lines))
    assert with_cda.identity["cda_version"] == 3 and with_cda.identity["cda_set"]
    assert "REF7" not in str(with_cda.identity)                           # hashed, never kept
    assert [p.text for p in with_cda.pages] == [p.text for p in plain.pages]
    assert plain.identity == {}


def test_two_copies_in_one_request_count_once():
    out = _round(("a.docx", s.cardio_docx()), ("a.txt", _txt(s.CARDIO_LINES)))
    assert len(out.documents) == 1 and _warn(out, "File 2 della richiesta: stesso testo del Documento 1")
