"""Update rounds (PLAN §1.1): the client sends the new documents with the last summary we sent.

The returned summary is trusted as received, edited or not; old items pass through unchanged and
never reach the AI; new items are marked; the numbering of documents continues.
"""

import json

import pytest

from cmdoc.cli import main
from cmdoc.extract import DocumentError
from cmdoc.models import PatientSummary
from cmdoc.pipeline import summarize
from cmdoc.summarize.render import render_html
from tests.fixtures import synthetic as s
from tests.test_summary import ScriptedLLM


class RecordingLLM(ScriptedLLM):
    def __init__(self):
        self.prompts = []

    def extract(self, system, user, schema):
        self.prompts.append(system + "\n" + user)
        return super().extract(system, user, schema)


def _sec(summary):
    return {x.key: x for x in summary.sections}


def _first_round(pdf=None):
    return summarize([("a.pdf", pdf or s.discharge_pdf())], patient_cf=s.CF_ANNA, llm=ScriptedLLM())


def test_update_keeps_old_items_adds_sources_and_marks_new_ones():
    first = _first_round()
    assert first.sequence == 1 and not any(i.new for x in first.sections for i in x.items)

    upd = summarize([("b.docx", s.cardio_docx())], patient_cf=s.CF_ANNA, llm=ScriptedLLM(),
                    previous_summary=first.model_dump_json())
    sec = _sec(upd)
    assert upd.sequence == 2
    assert [d.document_id for d in upd.documents] == ["D1", "D2"]           # numbering continues
    assert upd.documents[0] == first.documents[0]

    problems = sec["problemi"].items
    assert len(problems) == 1 and not problems[0].new                       # same problem: old item...
    assert [x.document_id for x in problems[0].sources] == ["D1", "D2"]     # ...with the new source
    assert [(i.text, i.new) for i in sec["allergie"].items] == [("Penicillina", False)]

    visits = sec["visite_ricoveri"].items
    assert len(visits) == 2 and sum(i.new for i in visits) == 1
    assert all(i.new for i in sec["parametri_vitali"].items if i.sources[0].document_id == "D2")
    assert not any(i.new for x in upd.sections for i in x.items if all(src.document_id == "D1" for src in i.sources))

    html = render_html(upd)
    assert "aggiornamento n. 1" in html and "class='new'>nuovo" in html


def test_doctor_edits_are_carried_forward_and_never_sent_to_the_ai():
    data = json.loads(_first_round().model_dump_json())
    secs = {x["key"]: x for x in data["sections"]}
    secs["allergie"]["items"][0]["text"] = "Penicillina (orticaria, confermata dal medico)"
    secs["problemi"]["items"] = []                                          # the doctor deleted it
    secs["terapie"]["items"] = [{"text": "Levotiroxina 50 mcg"}]             # added, no source, no origin
    secs["esenzioni"]["items"] = [{"text": "Esenzione 031"}]

    llm = RecordingLLM()
    upd = summarize([("b.docx", s.cardio_docx())], patient_cf=s.CF_ANNA, llm=llm,
                    previous_summary=json.dumps(data))
    sec = _sec(upd)
    assert [i.text for i in sec["allergie"].items] == ["Penicillina (orticaria, confermata dal medico)"]
    added = sec["terapie"].items[0]
    assert (added.text, added.origin, added.sources, added.new) == ("Levotiroxina 50 mcg", "esterno", [], False)
    assert [i.text for i in sec["esenzioni"].items] == ["Esenzione 031"] and sec["esenzioni"].note is None
    # deleted by the doctor, written again in the new report: shown again, as new
    assert [(i.text, i.new, i.sources[0].document_id) for i in sec["problemi"].items] == \
           [("Ipertensione arteriosa", True, "D2")]

    assert llm.prompts and not any("confermata dal medico" in p or "Levotiroxina" in p for p in llm.prompts)
    assert "non indicata (voce ricevuta con la sintesi precedente)" in render_html(upd)


def test_a_document_already_in_the_summary_is_ignored():
    pdf = s.discharge_pdf()                    # the same bytes (each new PDF carries its creation time)
    first = _first_round(pdf)
    upd = summarize([("again.pdf", pdf)], patient_cf=s.CF_ANNA, llm=ScriptedLLM(),
                    previous_summary=first)
    assert len(upd.documents) == 1 and upd.sequence == 2
    assert any("già presente nella sintesi" in w for w in upd.warnings)
    assert not any(i.new for x in upd.sections for i in x.items)
    assert upd.verification.proposed == 0                                   # nothing went to the AI


def test_only_the_last_five_values_per_lab_test_are_kept():
    prev = None
    for n, (when, glucose) in enumerate([("20210110", "101"), ("20220110", "112"), ("20230110", "123"),
                                         ("20240110", "134"), ("20250110", "145"), ("20260110", "156")], 1):
        prev = summarize([(f"lab{n}.xml", s.lab_cda(when=when + "083000+0100", glucose=glucose))],
                         patient_cf=s.CF_ANNA, llm=None, previous_summary=prev)
    assert prev.sequence == 6 and [d.document_id for d in prev.documents] == [f"D{i}" for i in range(1, 7)]
    glucose = [i for i in _sec(prev)["indagini"].items if i.details.get("analita") == "Glucosio"]
    assert [i.details["valore"] for i in glucose] == ["156", "145", "134", "123", "112"]   # newest first
    assert glucose[0].new and not any(i.new for i in glucose[1:])
    assert any("ultimi 5 valori" in w and "4 valori più vecchi omessi" in w for w in prev.warnings)
    assert len(_sec(prev)["visite_ricoveri"].items) == 6                    # visits: all kept


@pytest.mark.parametrize("raw, reason", [
    (b"not json", "non è nel formato"),
    (b"{}", "non è nel formato"),
    (json.dumps({"schema_version": "2.0", "documents": [], "sections": []}).encode(), "non supportata"),
    (b" " * (2 * 1024 * 1024 + 1), "oltre il limite"),
])
def test_an_invalid_previous_summary_is_refused_with_the_reason(raw, reason):
    with pytest.raises(DocumentError, match=reason):
        summarize([("e.txt", s.eco_txt())], llm=None, previous_summary=raw)


def test_a_previous_summary_of_schema_1_0_is_accepted():
    data = json.loads(_first_round().model_dump_json())
    data["schema_version"] = "1.0"
    for sec in data["sections"]:
        for it in sec["items"]:
            it.pop("new")
    data.pop("sequence")
    upd = summarize([("b.docx", s.cardio_docx())], patient_cf=s.CF_ANNA, llm=None, previous_summary=json.dumps(data))
    assert upd.sequence == 2 and upd.schema_version == "1.1"


def test_cli_update_round(tmp_path, capsys):
    (tmp_path / "a.pdf").write_bytes(s.discharge_pdf())
    (tmp_path / "b.docx").write_bytes(s.cardio_docx())
    assert main(["summarize", str(tmp_path / "a.pdf"), "--no-ai", "--json", str(tmp_path / "s1.json")]) == 0
    assert main(["summarize", str(tmp_path / "b.docx"), "--no-ai", "--previous", str(tmp_path / "s1.json"),
                 "--json", str(tmp_path / "s2.json")]) == 0
    s2 = PatientSummary.model_validate_json((tmp_path / "s2.json").read_text())
    assert s2.sequence == 2 and len(s2.documents) == 2
