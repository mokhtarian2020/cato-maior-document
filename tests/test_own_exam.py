"""The report's own exam is not a procedure (verify.own_exam). Synthetic reports only.

Seen on real radiology reports: the models listed the exam heading, its code and dose line, or its
technique line as a performed procedure (MODEL_COMPARISON_RESULTS §3, §8)."""

import dataclasses

from cmdoc.extract import Page, extract
from cmdoc.summarize.verify import Verifier, own_exam
from cmdoc.understand.pseudonymize import Pseudonymizer

REASON = "è l'esame del referto stesso, non una procedura"

RX = """AZIENDA SANITARIA DI PROVA - UOC RADIOLOGIA
Paziente: PROVA MARIO
RX GINOCCHIO DESTRO L.L. [88271] Classe dose: II
Data esame: 12/01/2026

Controllo post-operatorio di posizionamento di protesi di ginocchio.
Esame eseguito in due proiezioni.
Protesi in sede, normalmente orientata, senza segni di mobilizzazione.
Rispetto al precedente esame del 10/06/2025 quadro invariato.
Si consiglia TC di controllo.
"""

TC = """TC TORACE SENZA MDC
Esame TC del torace eseguito senza iniezione di mdc e.v.
Non addensamenti parenchimali in atto. Esiti di lobectomia superiore destra.
"""

ECO = """ECOGRAFIA ADDOME SUPERIORE
Ecografia dell'addome superiore.
Fegato di dimensioni regolari. Colecisti ablata.
"""

BIOPSY = """AGOBIOPSIA ECOGUIDATA TIROIDE
Agobiopsia ecoguidata del nodulo del lobo destro, eseguita senza complicanze.
"""

CAPS = """RX ADDOME DIRETTO
ESITI DI COLECISTECTOMIA. NON LIVELLI IDROAEREI.
"""

LETTER = """Lettera di dimissione
Durante il ricovero TC encefalo eseguita senza mdc: negativa per lesioni acute.
"""


def _proc(text: str, quote: str, report: str, title: str, exam_report: bool = True, date: str = "12/01/2026"):
    doc = extract(report.encode(), document_id="D1")
    p = Pseudonymizer(["PROVA MARIO"])
    pdoc = dataclasses.replace(doc, pages=[Page(x.number, p.apply(x.text), x.ocr, x.label) for x in doc.pages])
    v = Verifier(p)
    item = v.check("procedure", {"testo": text, "citazione": quote, "pagina": 1, "negato": False}, doc, pdoc,
                   {1: None}, title, date, exam_findings=[] if exam_report else None, exam_report=exam_report)
    return item, v


def test_the_exam_heading_and_its_code_and_dose_line_are_not_procedures():
    for text, quote in [("RX ginocchio destro L.L.", "RX GINOCCHIO DESTRO L.L."),
                        ("RX ginocchio destro", "RX GINOCCHIO DESTRO L.L. [88271] Classe dose: II")]:
        item, v = _proc(text, quote, RX, "RX GINOCCHIO DESTRO L.L.")
        assert item is None and v.dropped[REASON] == 1, quote


def test_the_technique_line_is_not_a_procedure():
    item, v = _proc("Esame in due proiezioni", "Esame eseguito in due proiezioni.", RX, "RX GINOCCHIO DESTRO L.L.")
    assert item is None and v.dropped[REASON] == 1
    item, v = _proc("Esame TC del torace eseguito senza iniezione di mdc e.v.",
                    "Esame TC del torace eseguito senza iniezione di mdc e.v.", TC, "TC TORACE SENZA MDC")
    assert item is None and v.dropped[REASON] == 1


def test_the_title_repeated_in_the_body_is_not_a_procedure():
    item, v = _proc("Ecografia dell'addome superiore", "Ecografia dell'addome superiore.", ECO,
                    "ECOGRAFIA ADDOME SUPERIORE")
    assert item is None and v.dropped[REASON] == 1


def test_real_procedures_in_an_exam_report_are_kept():
    for text, quote, report, title in [
        ("posizionamento di protesi di ginocchio",
         "Controllo post-operatorio di posizionamento di protesi di ginocchio.", RX, "RX GINOCCHIO DESTRO L.L."),
        ("lobectomia superiore destra", "Esiti di lobectomia superiore destra.", TC, "TC TORACE SENZA MDC"),
        ("Colecisti ablata", "Colecisti ablata.", ECO, "ECOGRAFIA ADDOME SUPERIORE"),
        ("colecistectomia", "ESITI DI COLECISTECTOMIA.", CAPS, "RX ADDOME DIRETTO"),
    ]:
        item, v = _proc(text, quote, report, title)
        assert item is not None and not v.dropped, quote


def test_an_interventional_report_keeps_its_own_procedure():
    item, v = _proc("Agobiopsia ecoguidata tiroide", "AGOBIOPSIA ECOGUIDATA TIROIDE", BIOPSY,
                    "AGOBIOPSIA ECOGUIDATA TIROIDE")
    assert item is not None and not v.dropped


def test_an_earlier_or_a_recommended_exam_is_not_the_reports_own():
    for text, quote in [("esame precedente", "Rispetto al precedente esame del 10/06/2025 quadro invariato."),
                        ("TC di controllo", "Si consiglia TC di controllo.")]:
        item, v = _proc(text, quote, RX, "RX GINOCCHIO DESTRO L.L.")
        assert not v.dropped[REASON], quote


def test_a_letter_has_no_own_exam():
    item, v = _proc("TC encefalo", "TC encefalo eseguita senza mdc: negativa per lesioni acute.", LETTER,
                    "Lettera di dimissione", exam_report=False, date="20/01/2026")
    assert item is not None and not v.dropped


def test_words_that_are_also_findings_do_not_count_as_an_intervention():
    lines = ["ECOCOLORDOPPLER TSA"]
    assert own_exam("Ecocolordoppler TSA", "ECOCOLORDOPPLER TSA", lines, "ECOCOLORDOPPLER TSA", None)
    # "anatomia", "operatore" and "displastico" are not interventions; "esiti", "protesi" are
    assert own_exam("Esame", "Esame eseguito con apparecchiatura multistrato, anatomia conservata.",
                    ["Esame eseguito con apparecchiatura multistrato, anatomia conservata."], None, None)
    assert own_exam("Esame ecografico", "Esame ecografico eseguito, operatore dipendente.",
                    ["Esame ecografico eseguito, operatore dipendente."], None, None)
    assert not own_exam("RX bacino", "RX BACINO: ESITI DI PROTESI ANCA", ["RX BACINO: ESITI DI PROTESI ANCA"], None, None)


SHOULDER = """PROVA MARIO
ECOGRAFIA SPALLA DESTRA
SPALLA DESTRA
Tendine sovraspinoso di spessore regolare.
"""


def test_a_heading_naming_only_the_body_part_is_the_exam():
    item, v = _proc("Spalla destra", "SPALLA DESTRA", SHOULDER, "ECOGRAFIA SPALLA DESTRA")
    assert item is None and v.dropped[REASON] == 1


def test_a_quote_that_is_only_the_patients_name_is_dropped_in_any_section():
    # seen on real reports: the patient's name line quoted as a procedure and as a problem; the restored
    # item showed the name as a clinical item
    for section in ("procedure", "problemi"):
        doc = extract(SHOULDER.encode(), document_id="D1")
        p = Pseudonymizer(["PROVA MARIO"])
        pdoc = dataclasses.replace(doc, pages=[Page(x.number, p.apply(x.text), x.ocr, x.label) for x in doc.pages])
        v = Verifier(p)
        item = v.check(section, {"testo": "Impianto di PMK", "citazione": "[PAZIENTE_1]", "pagina": 1, "negato": False},
                       doc, pdoc, {1: None}, "ECOGRAFIA SPALLA DESTRA", None, exam_report=True)
        assert item is None and v.dropped["la citazione contiene solo dati personali"] == 1, section


def test_findings_that_mention_density_or_volume_are_not_the_exam():
    for quote, title in [("Milza, pancreas e surreni nei limiti morfo-volumetrici a densitometria omogenea.", "TC ADDOME"),
                         ("Collo: ghiandole salivari nei limiti morfo-densitometrici.", "TC COLLO"),
                         ("Non lesioni ossee a carico degli elementi costali in esame.", "RX GRIGLIA COSTALE"),
                         ("Quadro ecografico compatibile con tiroidite.", "ECOGRAFIA TIROIDE")]:
        assert not own_exam(quote, quote, [quote], title, None), quote
