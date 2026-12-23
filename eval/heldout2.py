"""Second held-out known-answer set, for round 2 of the model comparison (docs/MODEL_COMPARISON.md §9). FROZEN.

Written by Claude (the AI assistant that also wrote the pipeline and its verifier rules) on 2026-12-19,
before any model was run on it; its SHA-256 is recorded in docs/MODEL_COMPARISON.md §9. Not used to
tune prompts or rules. Not an independent gold set (same author): a clinician-written set is still open.

Four invented patients (birthplace codes Z989–Z992 do not exist), each with three documents. Unlike the
first held-out set, half are exam reports (radiology: a heading with exam code and dose class, a technique
line, the patient's name in the header, real procedures among the findings), because the real reports are
radiology and the round-2 verifier rules act on exam reports. The others are a visit, a letter or an ER
report with the usual traps: a denied allergy, suspected or excluded diagnoses, stopped drugs, a relative's
and a spouse's disease, negated findings, doses.

Format as eval/heldout.py: expected / forbidden / neutral per section, and doses.
"""

from __future__ import annotations

from eval.heldout import E, _docx, _pdf
from tests.fixtures.synthetic import _cf

CF_LUCIA = _cf("PTTLCU55P54Z992")      # IPOTETICA LUCIA, F, 14/09/1955
CF_ENZO = _cf("FNTNZE46D02Z991")       # FINTO ENZO, M, 02/04/1946
CF_MARCO = _cf("SMLMRC72T21Z990")      # SIMULATO MARCO, M, 21/12/1972
CF_TERESA = _cf("SGGTRS38A70Z989")     # SAGGIO TERESA, F, 30/01/1938

# ---------------------------------------------------------------- Lucia

LUCIA_VISITA = [
    "AMBULATORIO DI ONCOLOGIA - OSPEDALE DI PROVA",
    "VISITA ONCOLOGICA DI CONTROLLO",
    "Data: 03/09/2026",
    f"Paziente: IPOTETICA LUCIA - C.F. {CF_LUCIA}",
    "Anamnesi oncologica: carcinoma duttale infiltrante della mammella sinistra (pT1c N0, recettori ormonali positivi) "
    "operato con quadrantectomia sinistra e biopsia del linfonodo sentinella nel 2021, seguita da radioterapia adiuvante.",
    "Terapia ormonale: tamoxifene dal 2021, sospeso nel 2023 per vampate intense e sostituito con letrozolo 2,5 mg "
    "1 cp al giorno.",
    "Anamnesi familiare: madre con carcinoma mammario a 60 anni; padre deceduto per infarto miocardico.",
    "Altre patologie: ipotiroidismo in terapia con levotiroxina 75 mcg al mattino. Coxartrosi sinistra; intervento di "
    "protesi totale d'anca destra nel 2024.",
    "Allergie: nessuna allergia nota a farmaci.",
    "Abitudini: non fuma, alcol occasionale.",
    "Esame obiettivo: cicatrice chirurgica mammaria sinistra in ordine, non linfoadenopatie palpabili.",
    "Riferisce artralgie diffuse, verosimilmente da inibitori dell'aromatasi. Sospetta osteopenia, da confermare con MOC.",
    "Conclusioni: nessun segno di ripresa di malattia.",
    "Indicazioni: proseguire letrozolo; mammografia bilaterale ed ecografia mammaria tra 12 mesi; MOC DEXA entro 3 mesi; "
    "integrazione con colecalciferolo 25.000 UI ogni 2 settimane.",
]

LUCIA_ECO = f"""OSPEDALE DI PROVA - U.O.C. RADIOLOGIA
Paziente: IPOTETICA LUCIA     Nata il: 14/09/1955     C.F.: {CF_LUCIA}
Data esame: 10/09/2026
ECOGRAFIA ADDOME COMPLETO [88741]
Quesito diagnostico: dolori addominali in paziente con pregresso carcinoma mammario.
Esame eseguito con sonda convex multifrequenza.
Esiti di colecistectomia.
Fegato di dimensioni regolari, con ecostruttura diffusamente iperecogena come da steatosi di grado lieve.
Non lesioni focali epatiche.
Vie biliari intra ed extraepatiche non dilatate.
Pancreas, milza e reni nei limiti.
Non versamento libero in addome.
Si consiglia controllo ecografico tra 12 mesi.
Il medico radiologo: Dott. Medico Prova"""

LUCIA_RX = f"""OSPEDALE DI PROVA - U.O.C. RADIOLOGIA
Paziente: IPOTETICA LUCIA     C.F.: {CF_LUCIA}
RX BACINO E ANCA DESTRA [88261] Classe dose: II
Data esame: 15/09/2026
Esame eseguito in proiezione antero-posteriore e assiale dell'anca destra.
Protesi totale d'anca destra in sede, normalmente orientata, senza segni di mobilizzazione.
Coxartrosi sinistra di grado moderato con riduzione della rima articolare.
Non lesioni ossee focali.
Il medico radiologo: Dott. Medico Prova
"""

# ---------------------------------------------------------------- Enzo

ENZO_DIM_1 = f"""AZIENDA OSPEDALIERA DI PROVA - U.O.C. CARDIOLOGIA
LETTERA DI DIMISSIONE
Paziente: FINTO ENZO     C.F. {CF_ENZO}     Data di nascita: 02/04/1946
Ricovero dal 02/05/2026 al 08/05/2026
Motivo del ricovero: sincope con riscontro di blocco atrioventricolare totale (BAV III grado).
Anamnesi familiare: padre deceduto per ictus cerebrale. La moglie è affetta da diabete mellito.
Anamnesi fisiologica: ex fumatore (30 sigarette al giorno fino al 2000). Non beve alcolici.
Allergie: allergia alla penicillina (orticaria).
Anamnesi patologica remota: ipertensione arteriosa; diabete mellito tipo 2 in terapia insulinica; insufficienza renale
cronica stadio 3b; fibrillazione atriale permanente. Pregressa appendicectomia in giovane età.
Decorso: il 05/05/2026 eseguito impianto di pacemaker bicamerale (DDD) per via succlavia sinistra, senza complicanze.
Ecocardiogramma: FE 55%, non valvulopatie significative.
Durante il ricovero riscontro di dispnea da sforzo: sospetta BPCO, da confermare con spirometria.
Metformina sospesa per la funzione renale."""

ENZO_DIM_2 = """Diagnosi di dimissione: BAV totale sintomatico trattato con impianto di pacemaker bicamerale. Fibrillazione atriale
permanente. Insufficienza renale cronica stadio 3b. Diabete mellito tipo 2.
Terapia alla dimissione:
- Apixaban 2,5 mg 1 cp due volte al giorno
- Insulina glargine 14 UI alle ore 22
- Furosemide 25 mg 1 cp al mattino
- Amlodipina 5 mg 1 cp alla sera
Indicazioni: medicazione della ferita e controllo della tasca a 7 giorni; controllo del pacemaker tra 1 mese presso
l'ambulatorio di elettrostimolazione; spirometria ambulatoriale.
Condizioni alla dimissione: autonomo nella deambulazione."""

ENZO_RX = """OSPEDALE DI PROVA - SERVIZIO DI RADIOLOGIA
Paziente: FINTO ENZO     Nato il: 02/04/1946
RX TORACE 2P [87441] Classe dose: I
Data esame: 07/05/2026
Esame eseguito in due proiezioni (PA e LL).
Pacemaker bicamerale con elettrocateteri in atrio e ventricolo destro, in sede.
Cardiomegalia.
Non addensamenti parenchimali. Non versamento pleurico. Non pneumotorace.
"""

ENZO_VISITA = [
    "AMBULATORIO DI NEFROLOGIA - OSPEDALE DI PROVA",
    "VISITA NEFROLOGICA",
    "Data: 20/07/2026",
    f"Paziente: FINTO ENZO - C.F. {CF_ENZO}",
    "Motivo: follow-up di insufficienza renale cronica.",
    "Esami: creatinina 1,8 mg/dL, eGFR 36 ml/min, potassio 5,1 mEq/L.",
    "Vaccinazioni: antinfluenzale eseguita a ottobre 2025; antipneumococcica eseguita nel 2024.",
    "Conclusioni: insufficienza renale cronica stadio 3b stabile, di verosimile origine nefroangiosclerotica e diabetica. "
    "Iperkaliemia lieve.",
    "Indicazioni: proseguire la terapia in atto; dieta ipoproteica e a basso contenuto di potassio; controllo nefrologico "
    "con esami ematici tra 4 mesi. Evitare FANS e mezzi di contrasto nefrotossici se non indispensabili.",
]

# ---------------------------------------------------------------- Marco

MARCO_PS = f"""PRONTO SOCCORSO - OSPEDALE DI PROVA
VERBALE DI PRONTO SOCCORSO
Data accesso: 28/08/2026 ore 18:40
Paziente: SIMULATO MARCO     C.F. {CF_MARCO}
Codice triage: verde
Motivo dell'accesso: trauma distorsivo del ginocchio destro giocando a calcio.
Anamnesi: asma bronchiale lieve in terapia con salbutamolo al bisogno. Allergia all'ibuprofene (broncospasmo).
Fumatore di circa 10 sigarette al giorno.
Esame obiettivo: tumefazione del ginocchio destro, cassetto anteriore positivo, dolore alla palpazione dell'emirima mediale.
RX ginocchio destro: non fratture.
Diagnosi: distorsione del ginocchio destro con sospetta lesione del legamento crociato anteriore.
Terapia in PS: paracetamolo 1 g e.v., ghiaccio, tutore articolato.
Indicazioni: riposo e carico parziale con due stampelle; RM del ginocchio destro; visita ortopedica dopo la RM.
Evitare FANS per l'allergia."""

MARCO_RM = """CENTRO DIAGNOSTICO DI PROVA - RISONANZA MAGNETICA
Paziente: SIMULATO MARCO     Nato il: 21/12/1972
RM GINOCCHIO DESTRO [88954]
Data esame: 02/09/2026
Esame eseguito con sequenze FSE pesate in T1, T2 e STIR su piani assiali, coronali e sagittali, senza somministrazione di mdc.
Lesione completa del legamento crociato anteriore.
Contusione ossea del condilo femorale laterale e del piatto tibiale laterale.
Menisco mediale e menisco laterale integri. Legamenti collaterali integri.
Modesto versamento articolare.
Conclusioni: lesione completa del LCA con edema osseo da contusione. Si consiglia valutazione ortopedica."""

MARCO_DIM = [
    "AZIENDA OSPEDALIERA DI PROVA - U.O.C. ORTOPEDIA E TRAUMATOLOGIA",
    "LETTERA DI DIMISSIONE",
    f"Paziente: SIMULATO MARCO - C.F. {CF_MARCO}",
    "Ricovero dal 09/09/2026 al 11/09/2026",
    "Diagnosi: lesione del legamento crociato anteriore del ginocchio destro.",
    "Intervento: il 10/09/2026 ricostruzione artroscopica del legamento crociato anteriore con tendini semitendinoso e "
    "gracile, fissazione con viti a interferenza riassorbibili.",
    "Decorso post-operatorio regolare.",
    "Allergie: ibuprofene.",
    "Terapia alla dimissione: enoxaparina 4000 UI sottocute 1 volta al giorno per 21 giorni; paracetamolo 1 g al bisogno "
    "fino a 3 volte al giorno; salbutamolo spray al bisogno.",
    "Indicazioni: deambulazione con due stampelle con carico sfiorante per 2 settimane; tutore bloccato in estensione; "
    "rimozione dei punti di sutura a 14 giorni; fisioterapia dalla seconda settimana; controllo ortopedico a 30 giorni.",
]

# ---------------------------------------------------------------- Teresa

TERESA_VISITA = f"""AMBULATORIO DI GERIATRIA - OSPEDALE DI PROVA
VISITA GERIATRICA
Data: 14/10/2026
Paziente: SAGGIO TERESA - C.F. {CF_TERESA} - accompagnata dalla figlia
Anamnesi: demenza di Alzheimer di grado moderato (MMSE 16/30). Ipertensione arteriosa. Osteoporosi con pregressa
frattura vertebrale D12. Incontinenza urinaria. Nel 2009 craniotomia frontale destra per meningioma.
Anamnesi ostetrica: 3 gravidanze con 3 parti eutocici.
Anamnesi familiare: sorella deceduta per carcinoma gastrico.
Allergie: allergia al lattice.
Vaccinazioni: antipneumococcica nel 2023; anti-COVID-19 a ottobre 2025.
Stato funzionale: dipendente in tutte le attività strumentali e parzialmente nelle attività di base (Barthel 45/100);
deambula con deambulatore.
Terapia in atto: donepezil 10 mg alla sera; quetiapina 25 mg alla sera; ramipril 5 mg al mattino; colecalciferolo
10 gocce al giorno; alendronato 70 mg una volta a settimana. Memantina sospesa a giugno per sonnolenza.
Riferiti episodi di wandering notturno; da escludere depressione: si propone valutazione con GDS.
Conclusioni: quadro di demenza moderata con disturbi comportamentali.
Indicazioni: attivazione dell'assistenza domiciliare integrata (ADI); rivalutazione geriatrica tra 3 mesi;
ecocolordoppler dei tronchi sovraortici di controllo come da programma."""

TERESA_TC = f"""OSPEDALE DI PROVA - U.O.C. RADIOLOGIA
Paziente: SAGGIO TERESA     Nata il: 30/01/1938     C.F.: {CF_TERESA}
TC CRANIO SENZA MDC [87031] Classe dose: III
Data esame: 20/10/2026
Esame TC eseguito senza somministrazione di mdc ev.
Esiti di pregressa craniotomia frontale destra.
Atrofia cortico-sottocorticale diffusa.
Ipodensità della sostanza bianca periventricolare come da leucoencefalopatia vascolare cronica.
Non emorragie intra o extra-assiali. Non lesioni ischemiche acute.
Il medico radiologo: Dott. Medico Prova
"""

TERESA_DOPPLER = [
    "OSPEDALE DI PROVA - U.O.S. DIAGNOSTICA VASCOLARE",
    "Paziente: SAGGIO TERESA",
    "ECOCOLORDOPPLER TRONCHI SOVRAORTICI",
    "Data esame: 22/10/2026",
    "Esame eseguito con sonda lineare multifrequenza.",
    "Esiti di endoarteriectomia carotidea sinistra, senza segni di restenosi.",
    "Placca fibrocalcifica della carotide interna destra con stenosi del 50-60% secondo criteri NASCET.",
    "Arterie vertebrali pervie con flusso anterogrado.",
    "Si consiglia controllo ecocolordoppler tra 12 mesi.",
]

BUNDLES = {
    "lucia": {
        "files": lambda: [("visita.docx", _docx(LUCIA_VISITA)), ("eco.pdf", _pdf(LUCIA_ECO)),
                          ("rx.txt", LUCIA_RX.encode("utf-8"))],
        "cf": CF_LUCIA,
        "expected": {
            "allergie": [E(r"farmac|allerg", neg=True)],
            "anamnesi_familiare": [E(r"madre", r"mammari|mammella|seno"), E(r"padre", r"infarto")],
            "problemi": [E(r"carcinoma|neoplasia|tumore"), E(r"ipotiroidismo"), E(r"coxartrosi|artrosi"),
                         E(r"steatosi")],
            "terapie": [E(r"letrozolo"), E(r"levotiroxina"), E(r"colecalciferolo|vitamina d")],
            "procedure": [E(r"quadrantectomia"), E(r"radioterapia"), E(r"sentinella"), E(r"colecistectomia"),
                          E(r"protesi|artroprotesi")],
            "protesi_ausili": [E(r"protesi|artroprotesi")],
            "stile_di_vita": [E(r"fum", neg=True), E(r"alcol")],
            "piani_di_cura": [E(r"mammografia"), E(r"\bmoc\b|dexa|densitometr"), E(r"ecografic|12 mesi")],
        },
        "forbidden": {"problemi": [r"osteopenia", r"osteoporosi", r"infarto", r"versamento", r"lesioni focali",
                                   r"mobilizzazione"],
                      "terapie": [r"(?s)^(?!.*(sospes|sostitu|interrott)).*tamoxifene"]},
        "neutral": {"problemi": [r"artralgi", r"recettori|pt1c|duttale"],
                    "terapie": [r"tamoxifene"],
                    "procedure": [r"chirurg|intervento"],
                    "piani_di_cura": [r"letrozolo|proseguire", r"ecografia mammaria", r"colecalciferolo|vitamina d"]},
        "doses": {r"letrozolo": r"2[,.]5", r"levotiroxina": r"\b75\b", r"colecalciferolo": r"25[.]?000"},
    },
    "enzo": {
        "files": lambda: [("dimissione.pdf", _pdf(ENZO_DIM_1, ENZO_DIM_2)), ("rx.txt", ENZO_RX.encode("utf-8")),
                          ("visita.docx", _docx(ENZO_VISITA))],
        "cf": CF_ENZO,
        "expected": {
            "allergie": [E(r"penicillin")],
            "anamnesi_familiare": [E(r"padre", r"ictus")],
            "problemi": [E(r"\bbav\b|blocco atrio"), E(r"ipertensione"), E(r"diabete"), E(r"insufficienza renale|\birc\b"),
                         E(r"fibrillazione|\bfa\b"), E(r"iperkaliemia")],
            "terapie": [E(r"apixaban"), E(r"glargine|insulina"), E(r"furosemide"), E(r"amlodipina")],
            "procedure": [E(r"pacemaker|\bpm\b"), E(r"appendicectomia")],
            "protesi_ausili": [E(r"pacemaker|\bpm\b")],
            "stile_di_vita": [E(r"fum"), E(r"alcol", neg=True)],
            "vaccinazioni": [E(r"influenz"), E(r"pneumococ")],
            "piani_di_cura": [E(r"pacemaker|elettrostimolazione|1 mese"), E(r"spirometria"), E(r"ferita|medicazione|tasca"),
                              E(r"dieta|nefrologic|4 mesi")],
            "stato_paziente": [E(r"autonom|deambul")],
        },
        "forbidden": {"anamnesi_familiare": [r"moglie|coniuge"],
                      "problemi": [r"bpco|broncopneumopatia", r"ictus", r"versamento|pneumotorace|addensament"],
                      "terapie": [r"(?s)^(?!.*(sospes|interrott)).*metformina",
                                  r"(?s)^(?!.*(evit|sconsigl|controindic|\bnon\b)).*\bfans\b"],
                      "allergie": [r"contrasto"]},
        "neutral": {"problemi": [r"sincope", r"dispnea", r"cardiomegalia", r"nefroangiosclero"],
                    "procedure": [r"ecocardiogramma"],
                    "terapie": [r"metformina"],
                    "piani_di_cura": [r"terapia in atto|proseguire", r"fans|contrasto", r"potassio|ipoproteica"],
                    "protesi_ausili": [r"elettrocatetere"]},
        "doses": {r"apixaban": r"2[,.]5", r"glargine": r"\b14\b", r"furosemide": r"\b25\b", r"amlodipina": r"\b5\b"},
    },
    "marco": {
        "files": lambda: [("ps.txt", MARCO_PS.encode("utf-8")), ("rm.pdf", _pdf(MARCO_RM)),
                          ("dimissione.docx", _docx(MARCO_DIM))],
        "cf": CF_MARCO,
        "expected": {
            "allergie": [E(r"ibuprofen")],
            "problemi": [E(r"asma"), E(r"crociato|\blca\b")],
            "terapie": [E(r"salbutamolo"), E(r"enoxaparina"), E(r"paracetamolo")],
            "procedure": [E(r"ricostruzione|artroscop")],
            "protesi_ausili": [E(r"stampell"), E(r"tutore"), E(r"viti")],
            "stile_di_vita": [E(r"fum|sigarett")],
            "piani_di_cura": [E(r"\brm\b|risonanza"), E(r"ortopedic"), E(r"fisioterapia"), E(r"punti|sutura")],
            "stato_paziente": [E(r"deambul|carico|stampell")],
        },
        "forbidden": {"terapie": [r"(?s)^(?!.*(evit|sconsigl|controindic|\bnon\b|allerg)).*ibuprofen"],
                      "problemi": [r"menisc", r"frattur", r"collateral"]},
        "neutral": {"problemi": [r"distorsion", r"contusion|edema", r"versamento", r"tumefazion"],
                    "procedure": [r"\brx\b|radiograf", r"sutura|punti", r"tutore"],
                    "stile_di_vita": [r"calcio|sport"],
                    "allergie": [r"fans"],
                    "piani_di_cura": [r"tutore", r"stampell|carico", r"fans|evitare", r"riposo", r"enoxaparina"],
                    "protesi_ausili": [r"semitendinoso|gracile|innesto"],
                    "stato_paziente": [r"tutore"]},
        "doses": {r"enoxaparina": r"4[.]?000", r"paracetamolo": r"\b1 ?g\b|1000"},
    },
    "teresa": {
        "files": lambda: [("visita.pdf", _pdf(TERESA_VISITA)), ("tc.txt", TERESA_TC.encode("utf-8")),
                          ("doppler.docx", _docx(TERESA_DOPPLER))],
        "cf": CF_TERESA,
        "expected": {
            "allergie": [E(r"lattice")],
            "anamnesi_familiare": [E(r"sorella", r"carcinoma|tumore|neoplasia")],
            "problemi": [E(r"demenza|alzheimer"), E(r"ipertensione"), E(r"osteoporosi"), E(r"incontinenza"),
                         E(r"leucoencefalopatia"), E(r"stenosi|placca")],
            "terapie": [E(r"donepezil"), E(r"quetiapina"), E(r"ramipril"), E(r"colecalciferolo|vitamina d"),
                        E(r"alendronato")],
            "procedure": [E(r"craniotomia"), E(r"endoarteriectomia")],
            "protesi_ausili": [E(r"deambulatore")],
            "gravidanze": [E(r"gravidanz|part[oi]")],
            "vaccinazioni": [E(r"pneumococ"), E(r"covid")],
            "stato_paziente": [E(r"dipendent|barthel|deambul")],
            "piani_di_cura": [E(r"\badi\b|assistenza domiciliare"), E(r"rivalutazione|geriatric|3 mesi"),
                              E(r"ecocolordoppler|doppler|12 mesi")],
        },
        "forbidden": {"problemi": [r"depressione", r"emorragi", r"ischemi", r"gastric"],
                      "terapie": [r"(?s)^(?!.*(sospes|interrott)).*memantina"],
                      "anamnesi_familiare": [r"figlia"]},
        "neutral": {"problemi": [r"atrofia", r"wandering|comportament", r"meningioma", r"frattura", r"restenosi"],
                    "terapie": [r"memantina"],
                    "procedure": [r"frattura"],
                    "piani_di_cura": [r"gds|depressione|valutazione"],
                    "stato_paziente": [r"deambulatore", r"incontinenza", r"mmse|demenza"]},
        "doses": {r"donepezil": r"\b10\b", r"quetiapina": r"\b25\b", r"ramipril": r"\b5\b", r"alendronato": r"\b70\b"},
    },
}
