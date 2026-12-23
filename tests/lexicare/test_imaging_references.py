# tests/test_imaging_references.py
"""Organ sizes judged against published normal ranges (core/data/imaging_references.json)."""
from datetime import datetime

import types

import pytest

from cmdoc.lexicare import rag_context

# cmdoc: LexiCare's comparator (comparison between two reports) is not part of this service.
# Tests reaching rag_context through it use rag_context directly; tests of the comparator itself are skipped.
c = types.SimpleNamespace(rag_context=rag_context)
_NO_COMPARATOR = pytest.mark.skip(reason="LexiCare comparator: not part of Cato Maior Document")
from cmdoc.lexicare import imaging_references as ir

WOMAN_47 = {"sex": "F", "age": 47, "cholecystectomy": False}
MAN_45 = {"sex": "M", "age": 45, "cholecystectomy": False}
ECO = "Ecografia Addome Completo"


# ── the data file itself ──
def test_every_limit_is_sourced_and_sane():
    data = ir.load()
    for m in data["measurements"]:
        assert m["limits"] and m["modalities"] and m["evidence"]
        for l in m["limits"]:
            assert l["source"] in data["sources"], (m["id"], l)
            assert l["low"] is not None or l["high"] is not None
            if l["low"] is not None and l["high"] is not None:
                assert l["low"] < l["high"]
    for s in data["sources"].values():
        assert s["citation"] and s["url"].startswith("http")


# ── facts ──
def test_patient_facts_from_codice_fiscale_and_report():
    assert ir.sex_from_codice_fiscale("VRDNNA77H67Z993L") == "F"
    assert round(ir.age_from_codice_fiscale("VRDNNA77H67Z993L", "25/03/2025")) == 48
    assert round(ir.age_from_codice_fiscale("RSSMRA10A01H501U", datetime(2025, 1, 2))) == 15    # 2010, not 1910
    assert ir.cholecystectomy_from_text("Esiti di colecistectomia. Coledoco di 9 mm.") is True
    assert ir.cholecystectomy_from_text("Colecisti distesa alitiasica.") is False
    assert ir.cholecystectomy_from_text("Fegato regolare.") is None


# ── lookup ──
def test_lookup_by_organ_measure_and_modality():
    assert ir.find("fegato – dl lobo dx", ECO)["id"] == "fegato_lobo_destro"
    assert ir.find("fegato – dl lobo sn", ECO) is None                    # left lobe: no reliable range
    assert ir.find("fegato – dl lobo dx", "TC Addome") is None            # ultrasound thresholds only
    assert ir.find("milza", ECO)["id"] == "milza_lunghezza"
    assert ir.find("milza – accessorio polare", ECO) is None
    assert ir.find("cisti rene sx", ECO) is None                          # lesions have no normal size
    assert ir.find("aorta – calibro", "TC Addome")["id"] == "aorta_addominale"


# ── liver: three published thresholds must agree ──
def test_liver_verdict_only_when_all_thresholds_agree():
    ref = ir.find("fegato – dl lobo dx", ECO)
    assert ir.judge(ref, 140, 180, WOMAN_47) == "peggiorata"
    assert ir.judge(ref, 140, 158, WOMAN_47) is None                      # above 155, not above 160/165
    assert ir.judge(ref, 120, 145, WOMAN_47) == "invariata"
    assert ir.judge(ref, 140, 180, {"sex": "F", "age": 10}) is None       # child: no liver reference


# ── spleen: height unknown → every height band of the sex must agree ──
def test_spleen_height_bands_and_children():
    ref = ir.find("milza", ECO)
    assert ir.judge(ref, 110, 150, WOMAN_47) == "peggiorata"              # above every female band (≤ 130)
    assert ir.judge(ref, 110, 125, WOMAN_47) is None                      # above some bands, not others
    assert ir.judge(ref, 110, 125, MAN_45) == "invariata"                 # not above the lowest male limit (125)
    assert ir.judge(ref, 110, 128, MAN_45) is None                        # above 125, inside 131–144
    assert ir.judge(ref, 110, 150, MAN_45) == "peggiorata"
    assert ir.judge(ref, 80, 115, {"sex": "M", "age": 7}) == "peggiorata"  # child 6–8 y: ≤ 95–100 mm
    assert ir.judge(ref, 80, 115, {"sex": "M", "age": None}) == "invariata"   # unknown age: adult bands only


# ── kidney: sex and age, two sources must agree ──
def test_kidney_sex_age_and_two_sources():
    ref = ir.find("rene – diametro longitudinale", ECO)
    assert ir.judge(ref, 105, 80, MAN_45) == "peggiorata"                 # atrophy: below 90 (EFSUMB) and 88.7 (men 41-50)
    assert ir.judge(ref, 105, 86, MAN_45) == "peggiorata"
    assert ir.judge(ref, 110, 128, MAN_45) is None                        # above 124.3 (Mashhad), inside 130 (EFSUMB)
    assert ir.judge(ref, 100, 86, {"sex": "F", "age": 70}) is None        # EFSUMB says small, elderly women's range normal


# ── bile duct: age and cholecystectomy ──
def test_bile_duct_age_and_cholecystectomy():
    ref = ir.find("via biliare", ECO)
    assert ir.judge(ref, 5, 9, MAN_45) == "peggiorata"                    # > 7 mm, gallbladder present
    assert ir.judge(ref, 5, 7.5, {**MAN_45, "cholecystectomy": True}) == "invariata"  # <= 8 mm after surgery
    assert ir.judge(ref, 5, 9, {**MAN_45, "cholecystectomy": True}) is None          # EFSUMB 8-10 mm: not judged
    assert ir.judge(ref, 5, 11, {**MAN_45, "cholecystectomy": True}) == "peggiorata"
    assert ir.judge(ref, 5, 9, {**MAN_45, "cholecystectomy": None}) is None          # unknown: limits disagree
    assert ir.judge(ref, 5, 8, {"sex": "M", "age": 75, "cholecystectomy": False}) is None   # elderly: 7,9 / 8,5 / 10


# ── the earlier size is judged for the patient at the earlier report ──
def test_earlier_size_judged_at_earlier_age_and_gallbladder_status():
    spleen, bile = ir.find("milza", ECO), ir.find("via biliare", ECO)
    boy_2, boy_4 = {"sex": "M", "age": 2.1}, {"sex": "M", "age": 4.5}
    # 95 mm at 2 y (limits 80/90) then 98 mm at 4.5 y (limits 90/95): not a worsening for the age
    assert ir.judge(spleen, 95, 98, boy_4) == "peggiorata"                # both judged at today's age
    assert ir.judge(spleen, 95, 98, boy_4, boy_2) is None                 # earlier limits: no false alarm
    assert ir.judge(spleen, 100, 96, boy_4, boy_2) == "migliorata"
    assert ir.judge(spleen, 50, 80, boy_4, {"sex": "M", "age": 0.1}) is None   # no limit under 3 months
    # 7.5 mm with the gallbladder (limit 7), then 7.8 mm after cholecystectomy (limits 8-10)
    before, after = {**MAN_45, "cholecystectomy": False}, {**MAN_45, "cholecystectomy": True}
    assert ir.judge(bile, 7.5, 7.8, after) == "invariata"
    assert ir.judge(bile, 7.5, 7.8, after, before) == "migliorata"
    assert ir.judge(bile, 5, 9, MAN_45, MAN_45) == ir.judge(bile, 5, 9, MAN_45)   # same facts: unchanged


def test_omocodic_codice_fiscale_keeps_sex_and_age():
    plain = ("RSSMRA80A41H501Z", "01/06/2025")
    for cf in ("RSSMRA8LA41H501Z", "RSSMRAULA4MH501Z"):                 # 0→L, 8→U, 1→M
        assert ir.sex_from_codice_fiscale(cf) == "F"
        assert ir.age_from_codice_fiscale(cf, plain[1]) == ir.age_from_codice_fiscale(*plain)


# ── portal vein: breathing phase unknown ──
def test_portal_vein_breathing_unknown():
    ref = ir.find("vena porta – calibro", ECO)
    assert ir.judge(ref, 11, 14, MAN_45) is None                          # > 13 but < 16
    assert ir.judge(ref, 11, 17, MAN_45) == "peggiorata"


# ── comparator integration ──
R1 = ("Fegato di volume regolare. dl lobo dx 140 mm,\nsn 105 mm\nVie biliari non dilatate.\n"
      "Milza di volume nella norma - dl 73 mm.")


def changes(new, old=R1):
    return c.rag_context.measurement_changes(new, [{"text": old}])


@_NO_COMPARATOR
def test_liver_crossing_every_threshold_is_a_worsening():
    out = c._apply_measured({"status": "migliorata", "explanation": "x", "method": c.METHOD_AI},
                            changes(R1.replace("140", "180").replace("105", "120")), WOMAN_47, ECO)
    assert out["status"] == "peggiorata" and out["basis"] == "riferimento"
    assert "≤ 155–165 mm" in out["explanation"] and "Riestra-Candelaria 2018" in out["explanation"]


@_NO_COMPARATOR
def test_large_move_inside_the_range_is_unchanged_and_returning_is_better():
    assert c._apply_measured(None, changes(R1.replace("140", "100")), WOMAN_47, ECO)["status"] == "invariata"
    big = R1.replace("140", "185")
    assert c._apply_measured(None, changes(R1.replace("140", "150"), old=big), WOMAN_47, ECO)["status"] == "migliorata"


@_NO_COMPARATOR
def test_unjudgeable_change_still_undetermined():
    hist = "Cisti corticale renale sinistra di 20 mm."
    assert c._apply_measured(None, changes(hist.replace("20", "30"), old=hist), WOMAN_47, ECO)["status"] == "non determinato"


def test_review_document_is_in_sync_with_the_data_file(tmp_path):
    import os, subprocess, sys
    root = os.path.join(os.path.dirname(__file__), "..")
    doc = os.path.join(root, "docs", "IMAGING_REFERENCES.md")
    script = os.path.join(root, "scripts", "render_imaging_references.py")
    if not (os.path.exists(doc) and os.path.exists(script)):
        return                                            # not shipped in the backend image
    before = open(doc, encoding="utf-8").read()
    subprocess.run([sys.executable, script], check=True, capture_output=True)
    assert open(doc, encoding="utf-8").read() == before, "run scripts/render_imaging_references.py"


# ── one size placed against its range (the patient summaries) ──
def test_status_of_one_size_only_when_every_applicable_limit_agrees():
    liver, spleen = ir.find("fegato – dl lobo dx", ECO), ir.find("milza", ECO)
    assert ir.status(liver, 180, WOMAN_47) == "sopra"                     # above 155, 160 and 165
    assert ir.status(liver, 140, WOMAN_47) == "nel_riferimento"
    assert ir.status(liver, 158, WOMAN_47) is None                        # above 155 only: no verdict
    assert ir.status(liver, 180, {"sex": "F", "age": 10}) is None         # child: no liver reference
    assert ir.status(spleen, 150, WOMAN_47) == "sopra"
    assert ir.status(spleen, 125, WOMAN_47) is None                       # depends on the height, never known
    assert ir.limits_text(liver, WOMAN_47) == "≤ 155–165 mm"
    assert ir.limits_text(liver, {"sex": "F", "age": 10}) == ""
    assert ir.describe(liver, WOMAN_47).endswith("≤ 155–165 mm")         # describe unchanged


def test_measure_names_as_reports_write_them():
    # seen in the report corpus: spleen "DIP 80mm", "diam long 185 mm"; "VBP 8 mm";
    # "Vena porta pervia di 10mm di calibro"; "Aorta addominale ectasica ed aneurismatica 6cm"
    assert ir.find("milza – dip", ECO)["id"] == "milza_lunghezza"
    assert ir.find("milza – diam long", ECO)["id"] == "milza_lunghezza"
    assert ir.find("milza – cranio caudale splenico", ECO)["id"] == "milza_lunghezza"
    assert ir.find("milza – dt", ECO) is None                             # transverse: no range
    assert ir.find("via biliare – vbp", ECO)["id"] == "via_biliare_principale"
    assert ir.find("vena porta – vena porta pervia", ECO)["id"] == "vena_porta"
    assert ir.find("aorta – ectasica ed aneurismatica", ECO)["id"] == "aorta_addominale"
    # an ectatic aorta is above the upper normal value (ESC 2024: 23 mm men, 19 mm women), so the
    # reference now agrees with the report's word instead of calling it normal (≤ 30 mm was the aneurysm limit)
    assert ir.find("aorta – aorta lievemente ectasica", ECO)["id"] == "aorta_addominale"
    assert ir.find("rene – rene dx", ECO) is None                         # bare size, value unknown: no reading


# ── every number was checked against its source ──
def test_every_source_records_how_it_was_verified():
    data = ir.load()
    assert data["status"].startswith("CHECKED AGAINST THE SOURCES")
    for key, s in data["sources"].items():
        assert s.get("verified"), key


# ── the part of the organ comes from the sentence: a chest aorta is never the abdominal one ──
def _ref(sentence, title):
    m = c.rag_context._measured_sentences(sentence, title)[0]
    return ir.find_for({"label": m["label"], "context": m["context"], "mm": m["mm"],
                        "lesion": m["lesion_name"] if m["lesion"] else None}, title)


def test_aorta_segment_from_the_sentence_and_the_exam_title():
    chest, abdomen = "TC Torace", ECO
    assert _ref("Ectasia dell'aorta ascendente (45 mm).", chest)["id"] == "aorta_ascendente"
    assert _ref("Il diametro dell'aorta toracica discendente (28 mm).", chest)["id"] == "aorta_toracica_discendente"
    assert _ref("Radice aortica 38 mm.", "Ecocardiogramma")["id"] == "aorta_radice"
    assert _ref("Aorta di calibro regolare (18 mm).", abdomen)["id"] == "aorta_addominale"   # the title says abdomen
    assert _ref("Aorta di calibro regolare (30 mm).", chest) is None                        # chest exam, no segment named
    assert _ref("Ectasia della radice aortica e dell'aorta ascendente (44 mm).", chest) is None   # two segments
    assert _ref("Aorta regolare. Arteria iliaca comune dx di 14 mm.", abdomen) is None           # another vessel


def test_aorta_upper_normal_values_by_sex_and_age():
    abd = ir.find("aorta – calibro", ECO, "aorta addominale")
    man_70, woman_50 = {"sex": "M", "age": 70}, {"sex": "F", "age": 50}
    assert ir.status(abd, 18, man_70) == "nel_riferimento"
    assert ir.status(abd, 25, man_70) is None                             # above ESC 23 mm, inside EFSUMB / Framingham
    assert ir.status(abd, 28, man_70) == "sopra"                          # ectatic: above every limit (26 mm)
    assert ir.status(abd, 22, woman_50) is None                           # above ESC 19 mm, inside EFSUMB 25 mm
    assert ir.status(abd, 26, woman_50) == "sopra"
    asc = ir.find("aorta", "TC Torace", "ectasia dell'aorta ascendente")
    assert ir.status(asc, 45, man_70) == "sopra" and ir.status(asc, 34, man_70) == "nel_riferimento"
    assert ir.status(asc, 36.5, {"sex": "F", "age": 50}) is None          # above ESC 36 mm, inside Framingham 36.8 mm
    assert ir.status(asc, 38, {"sex": "F", "age": 50}) == "sopra"         # above every limit for her age
    assert ir.limits_text(asc, man_70) == "≤ 40–43,4 mm"


def test_kidney_size_without_dimension_is_the_length_only_from_70_mm():
    assert _ref("Rene sinistro ridotto di volume (78 mm).", ECO)["id"] == "rene_lunghezza"
    assert _ref("Rene dx 88 mm.", ECO)["id"] == "rene_lunghezza"
    assert _ref("Rene sinistro: pelvi dilatata (15 mm).", ECO) is None    # 15 mm cannot be a kidney's length
    assert _ref("Rene destro con spessore parenchimale di 14 mm.", ECO) is None
    ref = ir.find("rene – rene dx", ECO, sizes=[78, 105])
    assert ir.status(ref, 78, MAN_45) == "sotto"
    assert ir.find("rene – rene dx", ECO, sizes=[105, 60]) is None        # one size of the series under 70 mm


def test_thyroid_lobes_and_isthmus_from_efsumb():
    title = "Ecografia Tiroide"
    assert _ref("Tiroide in sede ( diam ap.lobo dx 22 mm .lobo sn 21 mm ).", title)["id"] == "tiroide_lobo_ap"
    assert _ref("Istmo ispessito al giugulo 8mm.", title)["id"] == "tiroide_istmo"       # organ from the exam title
    assert _ref("Lobo destro: diametro longitudinale 52 mm.", title)["id"] == "tiroide_lobo_longitudinale"
    assert _ref("Nodulo dell'istmo di 6 mm.", title) is None                             # a lesion
    ap = ir.find("tiroide", ECO.replace("Addome Completo", "Tiroide"), "diam ap lobo dx")
    assert ir.status(ap, 16, MAN_45) == "nel_riferimento" and ir.status(ap, 22, MAN_45) == "sopra"
    assert ir.status(ap, 19, MAN_45) is None                              # 13-18 mm 'up to 20 mm'
    assert ir.status(ap, 11, MAN_45) == "nel_riferimento"                 # no lower limit: thyroids shrink with age
    assert _ref("Istmo regolare, a dx un micronidulo ipoecogeno di circa 3mm.", title) is None   # a nodule (misspelt)


def test_a_lesion_never_gets_an_organ_reference():
    assert ir.find_for({"label": "aorta", "context": "aorta addominale", "mm": 40, "lesion": "formazione"}, ECO) is None


def test_below_the_kidneys_is_the_aorta_not_the_kidney():
    m = c.rag_context._measured_sentences("Aorta addominale sottorenale ectasica (32 mm).", ECO)[0]
    assert m["organ"] == "aorta"
    assert _ref("Aorta addominale sottorenale ectasica (32 mm).", ECO)["id"] == "aorta_addominale"
