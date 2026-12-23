# tests/test_grounding.py
"""Deterministic DIAGNOSI checks (backend/core/grounding.py). The positive cases are the
error types confirmed by hand in the RAG evaluation; each has a counter-example that
must NOT be flagged."""

from cmdoc.lexicare import grounding as g


def reasons(diagnosi, report, history="", anomalie=()):
    return [r for i in g.check(diagnosi, report, history, anomalie) for r in i["reasons"]]


# ── side ───────────────────────────────────────────────────────────────
def test_side_conflict_flagged():
    report = "Mammella: Esiti di QUART a dx - Nodulectomia a sin. Regolare il profilo cutaneo bilaterale."
    assert "lato non coerente con il referto" in reasons("Mammella destra: presenza di nodulectomia.", report)


def test_side_conflict_displasia():
    report = "Mastectomia radicale a sin con impianto di espansore. Mammella dx con prevalenza fibroghiandolare per displasia micronodularae."
    assert "lato non coerente con il referto" in reasons("Mammella sinistra: displasia micronodularae.", report)


def test_same_side_not_flagged():
    report = "Cisti corticale a sin di 32 mm."
    assert reasons("Cisti corticale sinistra di 32 mm.", report) == []


def test_side_without_match_not_flagged():
    assert reasons("Gonartrosi destra.", "Esame eseguito senza mdc.") == []


# ── score ──────────────────────────────────────────────────────────────
def test_score_conflict_flagged():
    report = "cisti confluenti di 35 mm e di 30 mm, in assenza di contrast-enhancement (Bosniak IIf)."
    assert "classificazione diversa da quella del referto" in reasons("Cisti renali (Bosniak IIIf).", report)


def test_score_same_not_flagged():
    assert reasons("Cisti renali Bosniak IIf.", "cisti (Bosniak IIf).") == []


# ── global normal ──────────────────────────────────────────────────────
def test_global_normal_with_abnormal_findings_flagged():
    anomalie = ["Ridotta la fisiologica lordosi.", "Segni di cervicoartrosi con regolare ampiezza degli spazi intersomatici."]
    r = reasons("Il rachide cervicale appare normale. Non ci sono anomalie rilevate.", "…", anomalie=anomalie)
    assert r.count("giudizio di normalità in contrasto con i reperti") == 2


def test_global_normal_without_abnormal_findings_not_flagged():
    anomalie = ["Normale espansione dei campi polmonari.", "Non evidenti lesioni infiltrative in atto."]
    assert reasons("Esame radiologico del torace nella norma.", "…", anomalie=anomalie) == []


def test_local_normal_not_flagged():
    anomalie = ["Cisti renale sinistra di 35 mm."]
    assert reasons("Milza nella norma.", "Milza nella norma. Cisti renale sin 35 mm.", anomalie=anomalie) == []


# ── diagnosis not named ────────────────────────────────────────────────
def test_unnamed_ite_diagnosis_flagged():
    report = "Colecisti distesa, a pareti regolari, alitiasica. Fegato regolare."
    assert "diagnosi non presente nel referto" in reasons("Colecistite acuta.", report)


def test_named_ite_diagnosis_not_flagged():
    report = "Quadro ecografico compatibile con tiroidite cronica."
    assert reasons("Tiroidite cronica.", report) == []


def test_participle_not_flagged():
    assert reasons("Proiezioni eseguite in modo standard.", "Esame eseguito.") == []


# ── finalize ───────────────────────────────────────────────────────────
def test_finalize_removes_and_returns_comparison_separately():
    ai = {"diagnosi": "Steatosi epatica. Colecistite acuta.", "anomalie": ["Steatosi epatica"]}
    out = g.finalize(ai, "Fegato con steatosi. Colecisti alitiasica.", "", ["cisti rene sx: 28 mm (04/08/2023) → 35 mm"])
    assert out["diagnosi"] == "Steatosi epatica."            # no engineering note, no comparison inside the text
    assert out["confronto_misure"] == ["cisti rene sx: 28 mm (04/08/2023) → 35 mm"]
    assert out["diagnosi_modello"] == "Steatosi epatica. Colecistite acuta."
    assert out["verifica_diagnosi"][0]["sentence"] == "Colecistite acuta."


def test_finalize_leaves_error_results_alone():
    ai = {"errore": "referto_senza_contenuto", "messaggio": "x"}
    assert g.finalize(ai, "…") is ai


def test_wrapped_line_keeps_side_context():
    report = ("Mammelle con displasia fibrocistica a sin dove si apprezza una formazione\ncistica di circa 20mm. "
              "Piccola formazione cistica al QSE di dx di 2mm")
    assert reasons("Mammella sinistra: presenza di due cisti (20 mm e 5 mm).", report) == []


def test_scoped_normal_not_flagged():
    anomalie = ["La cicatrice appare arrosata ed ipertrofica."]
    assert reasons("Nessuna anomalia rilevante a livello linfonodale o pericicatriziale.", "…", anomalie=anomalie) == []


def test_free_and_intact_are_normal_findings():
    anomalie = ["Seni costofrenici liberi.", "Punti sternali integri."]
    assert reasons("L'esame è normale.", "…", anomalie=anomalie) == []


def test_global_normal_checked_against_report_when_model_lists_nothing():
    report = "Ridotta la fisiologica lordosi. Segni di cervicoartrosi. Non evidenza di lesioni ossee."
    assert "giudizio di normalità in contrasto con i reperti" in reasons("Il rachide cervicale appare normale.", report)
    normal = "Normale espansione dei campi polmonari. Non evidenti lesioni infiltrative in atto. Seni costofrenici liberi."
    assert reasons("Esame del torace nella norma.", normal) == []


def test_emptied_diagnosis_falls_back_to_verbatim_findings():
    ai = {"diagnosi": "Il rachide cervicale appare normale.", "anomalie": []}
    report = "Ridotta la fisiologica lordosi. Segni di cervicoartrosi. Non evidenza di lesioni ossee."
    out = g.finalize(ai, report)
    assert out["diagnosi"].startswith("Reperti principali riportati dal referto: Ridotta la fisiologica lordosi. Segni di cervicoartrosi.")
    assert "Non evidenza di lesioni ossee" not in out["diagnosi"]


# ── source attribution ─────────────────────────────────────────────────
HIST = ("[R1] RX GINOCCHIO DESTRO del 01/03/2024\nConservati i rapporti articolari. Segni di gonartrosi, in particolare al "
        "comparto femorotibiale interno.\n\n[R2] TC Torace del 05/02/2024\nNodulo di 5 mm al LID.")


def test_attribute_current_first():
    report = "Controllo post-operatorio di protesi di ginocchio. Conservati i rapporti articolari."
    assert g.attribute("Conservati i rapporti articolari.", report, g.history_blocks(HIST)) == "C"


def test_attribute_history_block_and_value():
    report = "Controllo post-operatorio di protesi di ginocchio. Prostesi in sede."
    blocks = g.history_blocks(HIST)
    assert g.attribute("Segni di gonartrosi, in particolare al comparto femorotibiale interno.", report, blocks) == "R1"
    assert g.attribute("Nodulo di 5 mm.", report, blocks) == "R2"            # value only in R2


def test_attribute_undetermined_when_no_evidence():
    assert g.attribute("Quadro clinico complesso.", "Fegato regolare.", g.history_blocks(HIST)) is None


def test_finalize_tags_history_sentences():
    ai = {"diagnosi": "Protesi in sede. Segni di gonartrosi, in particolare al comparto femorotibiale interno.", "anomalie": []}
    out = g.finalize(ai, "Controllo di protesi di ginocchio. Prostesi in sede, protesi regolare.", HIST)
    assert "interno. (fonte: RX GINOCCHIO DESTRO del 01/03/2024)" in out["diagnosi"]
    assert out["diagnosi"].startswith("Protesi in sede.") and out["fonti_diagnosi"]["Protesi in sede."] == "C"


# ── removed sentences: the report's own wording is put back (correct content is not lost) ──
def test_side_error_replaced_by_report_sentence():
    report = ("Mastectomia radicale a sin con impianto di espansore. "
              "Mammella dx con prevalenza fibroghiandolare per displasia micronodularae.")
    out = g.finalize({"diagnosi": "Mammella sinistra: displasia micronodularae.", "anomalie": []}, report)
    assert out["diagnosi"].startswith("Reperti principali riportati dal referto: Mammella dx con prevalenza")
    assert out["verifica_diagnosi"][0]["replaced_by"] == ["Mammella dx con prevalenza fibroghiandolare per displasia micronodularae."]
    assert out["diagnosi"] == "Reperti principali riportati dal referto: Mammella dx con prevalenza fibroghiandolare per displasia micronodularae."


def test_ite_error_keeps_the_correct_finding_of_the_same_sentence():
    report = "Diffusi segni di parodontopatia in recessione ossea orizzontale di II grado. Alveolisi periapicale di 31."
    ai = {"diagnosi": "Carie del 26. Parodontite con recessione ossea orizzontale di II grado e alveolite periapicale.",
          "anomalie": []}
    out = g.finalize(ai, report + " Carie del 26.")
    assert "Diffusi segni di parodontopatia in recessione ossea orizzontale di II grado." in out["diagnosi"]
    assert "alveolite" not in out["diagnosi"].split("[")[0]


def test_invented_diagnosis_without_counterpart_is_only_removed():
    out = g.finalize({"diagnosi": "Steatosi epatica. Colecistite acuta.", "anomalie": []},
                     "Fegato con steatosi. Colecisti distesa, a pareti regolari, alitiasica.")
    assert out["diagnosi"] == "Steatosi epatica."    # a normal gallbladder is not put back
    assert out["verifica_diagnosi"][0]["replaced_by"] == []


def test_stone_finding_put_back_for_wrong_ite():
    out = g.finalize({"diagnosi": "Colecistite litiasica.", "anomalie": []}, "Fegato regolare. Colecisti litiasica.")
    assert out["diagnosi"].startswith("Reperti principali riportati dal referto: Colecisti litiasica.")


def test_finding_already_in_the_answer_is_not_repeated():
    report = "Ridotta la fisiologica lordosi. Segni di cervicoartrosi."
    ai = {"diagnosi": "Ridotta la fisiologica lordosi. Il rachide cervicale appare normale.", "anomalie": []}
    out = g.finalize(ai, report)
    assert out["diagnosi"].count("Ridotta la fisiologica lordosi") == 1
    assert "Segni di cervicoartrosi." in out["diagnosi"]


def test_wrong_ite_puts_back_the_same_organ_finding():
    report = "Vescica a pareti regolari. Prostata di dimensioni aumentate (volume stimato 50 cc), globosa e disomogenea."
    out = g.finalize({"diagnosi": "Prostatite benigna. Considerare valutazione urologica.", "anomalie": []}, report)
    assert out["diagnosi"].startswith("Prostata di dimensioni aumentate (volume stimato 50 cc), globosa e disomogenea.")


def test_affirmed_pathology_with_regolare_is_abnormal():
    assert not g._is_normal("Segni di cervicoartrosi con regolare ampiezza degli spazi intersomatici.")
    assert g._is_normal("Fegato regolare senza lesioni focali.")


def test_footer_address_residue_not_quoted():
    report = "Fegato regolare. Radiologia Via F. Pirozzi, 20 - Di volume aumentato e disomogenea la prostata."
    assert g.abnormal_findings(report) == ["Di volume aumentato e disomogenea la prostata."]


# ── abnormal findings of earlier reports of the same exam that the current report does not mention ──
HIST_KNEE = ("[R1] RX GINOCCHIO DESTRO del 01/03/2024\nSevera gonartrosi tricompartimentale. Assenti calcificazioni.\n\n"
             "[R2] TC Torace del 05/02/2024\nNodulo di 5 mm al LID.")


def test_earlier_finding_not_mentioned_is_reported_with_source():
    out = g.finalize({"diagnosi": "Protesi in sede.", "anomalie": []}, "Controllo post-operatorio. Protesi in sede.",
                     HIST_KNEE, title="RX GINOCCHIO DESTRO")
    assert out["reperti_precedenti_non_citati"] == [{"finding": "Severa gonartrosi tricompartimentale.",
                                                      "title": "RX GINOCCHIO DESTRO", "date": "01/03/2024"}]
    assert out["diagnosi"] == "Protesi in sede."           # shown in its own box, not in the DIAGNOSI text


def test_earlier_finding_mentioned_with_other_words_or_negated_is_not_reported():
    assert g.unmentioned_findings("Artrosi femoro-tibiale.", HIST_KNEE, "RX GINOCCHIO DESTRO") == []   # gon-artros-i ~ artros-i
    hist = "[R1] RX POLSO DESTRO del 31/01/2024\nFrattura dell'epifisi distale di radio."
    assert g.unmentioned_findings("Non segni di frattura in atto.", hist, "RX POLSO DESTRO") == []


def test_other_exams_and_negated_earlier_text_ignored():
    assert g.unmentioned_findings("Protesi in sede.", HIST_KNEE, "RX ANCA") == []                     # other exam: no note
    hist = "[R1] TC Addome del 20/02/2024\nAassenza di versamento peritoneale."
    assert g.unmentioned_findings("Fegato regolare.", hist, "TC Addome") == []


# ── grade words the report never uses are deleted (deletion adds nothing) ──
def test_unsupported_grade_word_deleted():
    src = "Fegato di volume regolare. dl lobo dx 180 mm."
    assert g.strip_unsupported_grades("Fegato: lieve aumento del lobo destro.", src) == ("Fegato: aumento del lobo destro.", ["lieve"])
    assert g.strip_unsupported_grades("Marcata gonartrosi.", src) == ("Gonartrosi.", ["Marcata"])


def test_grade_word_used_by_the_report_is_kept():
    assert g.strip_unsupported_grades("Lieve steatosi epatica.", "Fegato con lieve steatosi.") == ("Lieve steatosi epatica.", [])


def test_negated_grade_and_empty_result_left_alone():
    assert g.strip_unsupported_grades("Linfonodi non significativi.", "Linfonodi.")[1] == []
    assert g.strip_unsupported_grades("Lieve.", "x")[1] == []


def test_finalize_records_deleted_grades():
    out = g.finalize({"diagnosi": "Lieve steatosi epatica.", "anomalie": []}, "Fegato con steatosi diffusa.")
    assert out["diagnosi"] == "Steatosi epatica." and out["gradi_rimossi"][0]["removed_words"] == ["Lieve"]


# ── findings list: the report's own sentences only ──
REPORT_ABD = ("Fegato di volume regolare Ecostruttura disomogenea senza lesioni nodulari. Vie biliari non dilatate. "
              "Colecisti distesa alitiasica. Rene destro: cisti corticale di 35 mm (Bosniak II). Milza nella norma.")


def test_altered_item_shows_the_report_wording():
    out, audit = g.ground_findings(["Rene destro: cisti corticale di 35 mm (Bosniak IIIf)."], REPORT_ABD)
    assert "Rene destro: cisti corticale di 35 mm (Bosniak II)." in out
    assert any(a["action"] == "sostituito" for a in audit)


def test_invented_and_normal_items_dropped_and_missed_finding_added():
    out, audit = g.ground_findings(["Colecistite acuta con pareti ispessite.", "Colecisti distesa alitiasica."], REPORT_ABD)
    assert not any("Colecist" in x for x in out)                                     # invented / normal: not listed
    assert out == ["Ecostruttura disomogenea senza lesioni nodulari.",            # the report's own sentence
                   "Rene destro: cisti corticale di 35 mm (Bosniak II)."]           # both added, report order
    assert {a["action"] for a in audit} == {"rimosso", "aggiunto"}


def test_negated_descriptor_is_normal():
    assert g._is_normal("Vie biliari non dilatate.")
    assert not g._is_normal("Dilatazione delle vie biliari.")


def test_more_negations_and_abnormal_descriptions():
    assert g._is_normal("Reni regolari, con seni renali apparentemente indenni da stasi e litiasi.")
    for x in ("Colecisti alitiasica con bile spessa.", "Colecisti sovradistesa a pareti regolari.",
              "Accentuazione della trama vasculo bronchiale senza lesioni infiltrative.", "Esiti di sternotomia.",
              "Non esibiti precedenti Modesto ispessimento mucoso basale nel seno mascellare dx."):
        assert not g._is_normal(x), x


def test_request_line_is_not_a_finding():
    assert g._report_sentences("Quesito: enfisema polmonare. Enfisema centrolobulare.") == ["Enfisema centrolobulare."]


def test_grade_kept_in_negated_sentences_and_comparisons():
    assert g.strip_unsupported_grades("Non evidenza di lesioni o altre anomalie significative.", "x")[1] == []
    assert g.strip_unsupported_grades("Gonartrosi bilaterale (destra più grave del sinistro).", "x")[1] == []


def test_unnamed_tumour_type_diagnosis_flagged():
    report = "Utero in RVF di volume regolare per l'età Ecostruttura miometriale disomogenea."
    assert "diagnosi non presente nel referto" in reasons("Utero: miomioma uterino.", report)
    assert "diagnosi non presente nel referto" in reasons("Mioma uterino.", report)
    assert reasons("Angioma epatico di 12 mm.", "Fegato: angioma di 12 mm al VI segmento.") == []
    assert reasons("Emisomi lombari.", "Emisomi a livello lombare.") == []


# ── laboratory findings: the laboratory's own values and abnormal marks ──
LAB = """ESAME EMOCROMOCITOMETRICO
WBC
  7,3
103/mm3
4.2 - 10.5
LYN
* 7,3
19,0 - 48,0
* 0,53
1.0 - 4.8
INR
  1,02
1.15 - 0.88
GLUCOSIO
  136 *
mg/dl
70 - 110
"""
LAB_VALUES = {"WBC": {"value": "7,3", "unit": "103/mm3", "reference": "4.2 - 10.5"},
              "LYN": {"value": "7,3", "unit": "", "reference": "19,0 - 48,0"},
              "INR": {"value": "1,02", "unit": "", "reference": "1.15 - 0.88"},
              "Glucosio": {"value": "136", "unit": "mg/dl", "reference": "70 - 110"},
              "Data stampa": {"value": "11", "unit": "", "reference": ""}}


def test_lab_findings_starred_and_out_of_range_only():
    out, _ = g.lab_findings(LAB, LAB_VALUES)
    assert out == ["LYN: 7,3 (rif. 19,0 - 48,0)", "Glucosio: 136 mg/dl (rif. 70 - 110)",
                   "LYN (altro valore): 0,53 (rif. 1.0 - 4.8)"]
    # WBC shares the number 7,3 with the starred LYN but is normal; INR's reversed range is normal; page junk ignored


def test_lab_inline_format_and_sediment():
    text = "Proteine: 45 * mg/dl (0 - 10)\nNitriti: ASSENTI\nSEDIMENTO: Tappeto di Emazie - Rari Leucociti"
    out, _ = g.lab_findings(text, {"Proteine": {"value": "45", "unit": "mg/dl", "reference": "0 - 10"},
                                   "Nitriti": {"value": "ASSENTI", "unit": "", "reference": ""}})
    assert out == ["Proteine: 45 mg/dl (rif. 0 - 10)", "Sedimento: Tappeto di Emazie - Rari Leucociti"]


# ── findings list: evidence-based classification (rag_evaluation/eval_findings.py) ──
def test_finding_status_devices_postsurgery_dental_msk():
    for s in ("Prostesi in sede.", "Pacemaker a sinistra.", "Esiti di nefrectomia destra.", "Colecisti ablata.",
              "Assenti numerosi elementi dentari.", "Assente 28.", "Inclusi 18 e 28.", "Tendinopatia del tibiale posteriore.",
              "Rettilineizzazione della fisiologica lordosi cervicale.", "Diverticolosi del sigma.",
              "Impegno mediastinico retrogiugulare dell'istmo.", "Bacino asimmetrico per prevalenza dell'ala iliaca sinistra."):
        assert g.finding_status(s) == "abnormal", s


def test_finding_status_normal_and_not_findings():
    for s in ("L’ecostruttura appare omogenea.", "Vie biliari intra ed extraepatiche non ectasiche.", "Impegno mediastinico assente.",
              "Canale vertebrale di ampiezza della norma.", "Vescica a pareti normospesse senza evidenza ecografica di formazioni "
              "aggettanti nel lume e/o calcoli endolume.", "Seno simmetrico dai due lati a struttura densa e compatta, micronodulare "
              "Tipo C di ACR.", "Aree di maggior addensamento ghiandolare prevalentemente ai quadranti supero-esterni.",
              "Assenza, bilateralmente, di immagini di calcoli e di dilatazione delle vie escretrici."):
        assert g.finding_status(s) == "normal", s
    assert g.finding_status("Esame ostacolato dal notevole meteorismo intestinale.") == "not_finding"
    assert g.finding_status("Assenza di calcoli, presenza di cisti parapieliche con dilatazione dei seni pielici.") == "abnormal"
    assert g.finding_status("Area di addensamento parenchimale al seg apicale del LSS.") == "abnormal"   # lung, not breast


def test_finding_status_lessons_from_the_fresh_report_sets():
    abnormal = ("Modica falda fluida a livello intrarticolare a sinistra.", "Prostata di volume lievemente incrementato.",
                "Nucleo splenico accessorio di 15 mm.", "Adenoma del lobo medio che si aggetta in vescica.",
                "Utero miomatoso ed annessi nei limiti.", "Pattern ecografico di tireopatia cronica.",
                "Non si apprezzano alterazioni del segnale a carico del parenchima cerebrale Cisti aracnoidea di 2,5 cm.",
                "Assenti 38 e 48.", "Edentulia.", "Enterocele.", "Colecisti in sede, microlitiasica.")
    normal = ("Utero ad isterometria involutiva, endometrio non rappresentato, miometrio omogeneo.",   # not "mioma"
              "Colecisti in sede,a pareti normospesse,alitiasica.", "Bilateralmentenon visibilità di microcalcificazioni.",
              "All'esame diretto non evidenza di immagini RX-opache a carattere patologico.",
              "Cavi ascellari liberi da significative linfoadenopatie.", "AP lobo dx:15,3mm Diam.",
              "Riconoscibili le membrane timpaniche.", "Dentizione mista.")
    not_finding = ("In relazione al quesito clinico si consiglia visita specialistica.",            # "quesito" ≠ "esito"
                   "Esame ostacolato dal notevole meteorismo intestinale con accentuazione delle austrature.",
                   "91.838Rossi Mario203.707^ Via Roma, 1 [paziente] SANTA MARINA li, 20/03/2024 TC CAVIGLIA DESTRA SENZA M.D.C.")
    for s in abnormal:
        assert g.finding_status(s) == "abnormal", s
    for s in normal:
        assert g.finding_status(s) == "normal", s
    for s in not_finding:
        assert g.finding_status(s) == "not_finding", s


def test_suggestion_naming_an_unreported_diagnosis_is_dropped():
    report = "Colecisti distesa alitiasica. Vie biliari non dilatate. Fegato di volume regolare."
    kept, removed = g.check_suggestions(
        ["Controllo ecografico addome completo in 6 mesi",
         "Follow-up per la colecistite alitiasica (valutare sintomatologia)"], report)
    assert kept == ["Controllo ecografico addome completo in 6 mesi"]
    assert removed[0]["suggestion"].startswith("Follow-up per la colecistite")


def test_suggestion_kept_when_report_or_history_names_the_diagnosis():
    assert g.check_suggestions(["Visita chirurgica per colecistite"], "Colecistite acuta litiasica.")[1] == []
    assert g.check_suggestions(["Controllo per l'angioma epatico"], "Fegato regolare.",
                               "[Ecografia del 2024]\nAngioma epatico di 12 mm.")[1] == []


def test_periodontal_disease_names_periodontitis_but_other_diseases_name_nothing_specific():
    assert g.check_suggestions(["Follow-up per la parodontite"],
                               "Diffusi segni di parodontopatia in recessione ossea orizzontale.")[1] == []
    # a generic '-patia' is not an equivalence: only the reviewed list (_NAMED_AS) counts
    assert g.check_suggestions(["Approfondimento per colangite"], "Quadro di colangiopatia.")[1] != []


def test_a_starred_value_takes_the_name_on_its_own_line_not_the_line_above():
    # urine report: "Glucosio ASSENTE mg/dl ASSENTE" above "Proteine 30 * mg/dl 0 - 10" became
    # "Glucosio ASSENTE mg/dl ASSENTE (altro valore): 30" — a glucose anomaly the report does not have
    text = ("ESAME CHIMICO FISICO DELLE URINE\nGlucosio ASSENTE mg/dl ASSENTE\nProteine 30 * mg/dl 0 - 10\n"
            "Emoglobina 0,50 * mg/dl ASSENTE\nfine referto")
    values = {"Proteine": {"value": "30", "unit": "mg/dl", "reference": "0 - 10"},
              "Emoglobina": {"value": "0,50", "unit": "mg/dl", "reference": "ASSENTE"}}
    found, _ = g.lab_findings(text, values)
    assert not any("Glucosio" in f for f in found)
    assert "Proteine: 30 mg/dl (rif. 0 - 10)" in found
