"""The verifier (nothing unsupported survives) and the summary rules, with a scripted AI."""

import dataclasses

from cmdoc.extract import Page, extract
from cmdoc.pipeline import summarize
from cmdoc.summarize.render import render_html
from cmdoc.summarize.verify import Verifier
from cmdoc.understand.pseudonymize import Pseudonymizer
from tests.fixtures import synthetic as s


def _check(section, raw, doc=None):
    doc = doc or extract(s.discharge_pdf(), document_id="D1")
    p = Pseudonymizer(["PROVA ANNA"])
    pdoc = dataclasses.replace(doc, pages=[Page(x.number, p.apply(x.text), x.ocr, x.label) for x in doc.pages])
    v = Verifier(p)
    return v.check(section, raw, doc, pdoc, {1: 1, 2: 2}, "Lettera di dimissione", "10/03/2026"), v


def test_verbatim_quote_is_kept_with_its_page():
    it, v = _check("terapie", {"testo": "Ramipril 5 mg", "citazione": "Ramipril 5 mg 1 cp al mattino", "pagina": 2,
                               "negato": False, "dose": "5 mg", "frequenza": "al mattino"})
    assert it is not None and it.sources[0].page == 2 and it.details["dose"] == "5 mg"


def test_invented_quote_is_dropped():
    it, v = _check("terapie", {"testo": "Aspirina 100 mg", "citazione": "Aspirina 100 mg al giorno", "pagina": 2, "negato": False})
    assert it is None and v.dropped["citazione non trovata nel documento"] == 1


def test_number_not_in_quote_is_dropped():
    it, v = _check("terapie", {"testo": "Ramipril 10 mg", "citazione": "Ramipril 5 mg 1 cp al mattino", "pagina": 2, "negato": False})
    assert it is None and v.dropped["numero non presente nella citazione"] == 1


def test_suspected_diagnosis_is_not_a_problem():
    it, v = _check("problemi", {"testo": "BPCO", "citazione": "Sospetta BPCO da confermare con spirometria.", "pagina": 2, "negato": False})
    assert it is None and v.dropped["diagnosi sospetta o da escludere"] == 1


def test_negation_must_be_in_the_quote_both_ways():
    it, _ = _check("stile_di_vita", {"testo": "Non beve alcolici", "citazione": "Non beve alcolici.", "pagina": 1, "negato": True})
    assert it is not None and it.negated
    it, v = _check("allergie", {"testo": "penicillina", "citazione": "allergia alla penicillina (orticaria)", "pagina": 1, "negato": True})
    assert it is None and v.dropped["negazione non presente nella citazione"] == 1


def test_text_not_supported_by_the_quote_shows_the_quote():
    it, v = _check("problemi", {"testo": "IPA", "citazione": "ipertensione arteriosa in trattamento dal 2015", "pagina": 1, "negato": False})
    assert it.text == "ipertensione arteriosa in trattamento dal 2015"


def test_date_not_in_quote_is_removed_not_invented():
    it, v = _check("procedure", {"testo": "Colecistectomia laparoscopica", "citazione": "Colecistectomia laparoscopica nel 2012.",
                                 "pagina": 1, "negato": False, "data": "03/2012"})
    assert it is not None and it.date is None


class ScriptedLLM:
    """Stands in for the model: answers from a script, like a model that also invents one item."""

    def info(self):
        from cmdoc.models import ModelInfo
        return ModelInfo(name="scripted", version="test")

    def extract(self, system, user, schema):
        keys = list(schema["properties"])
        out = {k: [] for k in keys}
        if "allergie" in keys and "LETTERA DI DIMISSIONE" in user:
            out["allergie"] = [{"testo": "Penicillina", "citazione": "allergia alla penicillina (orticaria)", "pagina": 1, "negato": False},
                               {"testo": "Aspirina", "citazione": "allergia all'aspirina", "pagina": 1, "negato": False}]
            out["problemi"] = [{"testo": "Ipertensione arteriosa", "citazione": "ipertensione arteriosa in trattamento dal 2015",
                                "pagina": 1, "negato": False}]
        if "allergie" in keys and "VISITA CARDIOLOGICA" in user:
            out["problemi"] = [{"testo": "Ipertensione arteriosa", "citazione": "nota ipertensione arteriosa", "pagina": 1, "negato": False}]
        return out


def test_pipeline_end_to_end_with_scripted_ai():
    files = [("a.pdf", s.discharge_pdf()), ("b.docx", s.cardio_docx()), ("c.xml", s.lab_cda())]
    summary = summarize(files, patient_cf=s.CF_ANNA, llm=ScriptedLLM())
    sec = {x.key: x for x in summary.sections}
    assert [d.patient_check for d in summary.documents] == ["corrisponde", "non verificabile", "corrisponde"] or \
           [d.patient_check for d in summary.documents] == ["corrisponde", "corrisponde", "corrisponde"]
    assert [i.text for i in sec["allergie"].items] == ["Penicillina"]            # the invented one is gone
    problems = sec["problemi"].items
    assert len(problems) == 1 and len(problems[0].sources) == 2                  # same problem, two documents
    assert sec["anamnesi_familiare"].note == "Non riportato nei documenti forniti"
    assert sec["esenzioni"].note.startswith("Dato della cartella clinica")
    assert summary.verification.proposed == 4 and summary.verification.kept == 3
    assert any(i.details.get("parametro") == "Pressione arteriosa" for i in sec["parametri_vitali"].items)
    assert len(sec["visite_ricoveri"].items) == 3
    html = render_html(summary)
    assert "BOZZA – non validata" in html and "scripted" not in html             # no model name where users look


def test_without_allergies_the_summary_says_not_known():
    summary = summarize([("e.txt", s.eco_txt())], llm=None)
    sec = {x.key: x for x in summary.sections}
    assert sec["allergie"].note == "Allergie non note: non riportate nei documenti forniti."
    assert any("Sezioni AI non compilate" in w for w in summary.warnings)


def test_documents_of_two_patients_are_refused():
    import pytest
    from cmdoc.extract import DocumentError
    with pytest.raises(DocumentError, match="pazienti diversi"):
        summarize([("a.pdf", s.discharge_pdf()), ("e.txt", s.eco_txt())], llm=None)


# ── failure modes measured on the synthetic gold set (eval/gold_eval.py) ──────────────────────

def test_quote_with_a_glued_heading_keeps_its_verbatim_part():
    it, v = _check("terapie", {"testo": "Metformina 1000 mg 1 cp due volte al giorno", "pagina": 2, "negato": False,
                               "citazione": "Terapia alla dimissione: - Metformina 1000 mg 1 cp due volte al giorno"})
    q = it.sources[0].quote
    assert "Metformina 1000 mg" in q and "Terapia alla dimissione" not in q and it.sources[0].page == 2
    it, v = _check("anamnesi_familiare", {"testo": "madre affetta da diabete mellito tipo 2", "pagina": 1, "negato": False,
                                          "citazione": "madre affetta da diab. mellito tipo 2"})   # a paraphrase stays out
    assert it is None


def test_suspicion_in_the_next_sentence_does_not_drop_the_diagnosis():
    doc = extract(s.ps_txt(), document_id="D1")
    raw = {"testo": "frattura composta del radio distale sinistro", "pagina": 1, "negato": False,
           "citazione": "Diagnosi: frattura composta del radio distale sinistro. Da escludere lesione legamentosa associata."}
    it, _ = _check("problemi", raw, doc)
    assert it is not None
    it, v = _check("problemi", {**raw, "testo": "lesione legamentosa associata"}, doc)
    assert it is None and v.dropped["diagnosi sospetta o da escludere"] == 1


def test_negation_written_in_the_item_is_kept_as_negation():
    it, v = _check("stile_di_vita", {"testo": "Non beve alcolici", "citazione": "Non beve alcolici.", "pagina": 1, "negato": False})
    assert it is not None and it.negated
    it, v = _check("allergie", {"testo": "allergie", "citazione": "nega allergie note", "pagina": 1, "negato": False},
                   extract(s.ps_txt(), document_id="D1"))
    assert it is None                                                 # "allergie" stated as present: wrong


def test_negative_family_history_is_a_negation():
    it, _ = _check("anamnesi_familiare", {"testo": "neoplasie", "citazione": "Familiarità negativa per neoplasie",
                                          "pagina": 1, "negato": True}, extract(s.ps_txt(), document_id="D1"))
    assert it is not None and it.negated


def test_lab_row_and_off_topic_items_are_dropped():
    doc = extract(s.lab_cda(), document_id="D1")
    it, v = _check("problemi", {"testo": "Emoglobina bassa", "citazione": "Emoglobina 11,2 g/dL 12,0 - 16,0", "pagina": 1,
                                "negato": False}, doc)
    assert it is None and v.dropped["valore di laboratorio (già nelle indagini)"] == 1
    it, v = _check("stile_di_vita", {"testo": "allergia alla penicillina", "citazione": "allergia alla penicillina (orticaria)",
                                     "pagina": 1, "negato": False})
    assert it is None and v.dropped["voce non pertinente alla sezione"] == 1


def test_item_repeated_in_a_less_specific_section_is_dropped():
    from cmdoc.models import Item, Source
    from cmdoc.summarize.verify import drop_cross_section_duplicates
    src = [Source(document_id="D1", locator="riga 1", quote="x")]
    mk = lambda t: Item(text=t, origin="AI", sources=src)                          # noqa: E731
    v = Verifier(Pseudonymizer([]))
    v.kept = 5
    out = drop_cross_section_duplicates({
        "procedure": [mk("colecistectomia")], "problemi": [mk("Esiti di colecistectomia"), mk("diabete mellito tipo 2")],
        "terapie": [mk("paracetamolo 1000 mg al bisogno")], "piani_di_cura": [mk("terapia: paracetamolo 1000 mg al bisogno")],
        "anamnesi_familiare": [mk("diabete mellito tipo 2")]}, v)
    assert [i.text for i in out["problemi"]] == ["diabete mellito tipo 2"]          # the mother's is not the patient's
    assert out["piani_di_cura"] == [] and v.kept == 3


def test_status_must_be_written_in_the_quote():
    it, v = _check("problemi", {"testo": "ipertensione arteriosa", "stato": "pregresso", "pagina": 1, "negato": False,
                                "citazione": "ipertensione arteriosa in trattamento dal 2015"})
    assert it is not None and it.status is None


def test_the_same_item_from_two_documents_is_one_item_with_two_sources():
    from cmdoc.models import Item, Source
    from cmdoc.summarize.assemble import _merge
    def mk(t, doc, dose=None):
        return Item(text=t, origin="AI", details={"dose": dose} if dose else {},
                    sources=[Source(document_id=doc, locator="riga 1", quote=t)])
    out = _merge([mk("penicillina", "D2"), mk("allergia alla penicillina (orticaria)", "D1")], contained=True)
    assert [i.text for i in out] == ["allergia alla penicillina (orticaria)"] and len(out[0].sources) == 2
    out = _merge([mk("Ramipril", "D2", "10 mg"), mk("Ramipril 5 mg 1 cp al mattino", "D1", "5 mg")], contained=True)
    assert len(out) == 2                                              # another dose: both stay


def test_in_an_exam_report_a_problem_must_be_an_abnormal_finding():
    doc = extract(s.eco_txt(), document_id="D1")
    findings = ["Fegato di dimensioni aumentate, diametro longitudinale del lobo destro 172 mm, ad ecostruttura "
                "diffusamente iperecogena come da steatosi."]
    p = Pseudonymizer(["TEST MARIO"])
    pdoc = dataclasses.replace(doc, pages=[Page(x.number, p.apply(x.text), x.ocr, x.label) for x in doc.pages])
    v = Verifier(p)
    ok = v.check("problemi", {"testo": "steatosi epatica con fegato di dimensioni aumentate", "pagina": 1, "negato": False,
                              "citazione": "Fegato di dimensioni aumentate"}, doc, pdoc, {1: None}, "Eco", None,
                 exam_findings=findings)
    normal = v.check("problemi", {"testo": "Reni in sede, di forma e dimensioni regolari", "pagina": 1, "negato": False,
                                  "citazione": "Reni in sede, di forma e dimensioni regolari."}, doc, pdoc, {1: None}, "Eco",
                     None, exam_findings=findings)
    assert ok is not None and normal is None and v.dropped["non è un reperto anomalo del referto"] == 1


def test_not_evident_is_a_negation():
    from cmdoc.summarize.verify import NEGATION
    assert NEGATION.search("Non evidenti lesioni infiltrative in atto.")
    assert NEGATION.search("Non si apprezzano versamenti.")


def test_a_care_plan_is_a_recommendation():
    doc = extract("Conservati i rapporti articolari. Non evidenti lesioni ossee.\nSi consiglia controllo tra 3 mesi.\n".encode(),
                  document_id="D1")
    no, v = _check("piani_di_cura", {"testo": "Conservati i rapporti articolari", "pagina": 1, "negato": False,
                                     "citazione": "Conservati i rapporti articolari."}, doc)
    yes, _ = _check("piani_di_cura", {"testo": "controllo tra 3 mesi", "pagina": 1, "negato": False,
                                      "citazione": "Si consiglia controllo tra 3 mesi."}, doc)
    assert no is None and yes is not None


def test_lab_rows_in_any_layout_are_not_problems_but_findings_with_a_size_are():
    from cmdoc.summarize.verify import _LAB_ROW
    for row in ["Proteine: 30 * mg/dl (0 - 10)", "Emoglobina: 0,03 * mg/dl (ASSENTE)", "Esterasi Leucocitaria: 75,0 * Leu/ul",
                "Emoglobina 11,2 g/dL 12,0 - 16,0"]:
        assert _LAB_ROW.search(row), row
    for text in ["nodulo di 12 mm (stabile)", "PA 150/90 mmHg, FC 98 bpm", "controllo tra 3 - 6 mesi",
                 "lesione solida di 9x9 cm", "Diabete mellito tipo 2 dal 2018."]:
        assert not _LAB_ROW.search(text), text
