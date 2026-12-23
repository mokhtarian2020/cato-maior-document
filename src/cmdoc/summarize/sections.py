"""Patient Summary sections (PLAN §3): Mediatec list, LOINC codes from HL7 Italia `cda2fhirPs`."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SectionDef:
    key: str
    title: str
    loinc: str | None
    mandatory: bool
    filled_by: str               # "ai" | "rules" | "record" (the clinical record, not the documents)
    ai_help: str = ""            # what the AI looks for (Italian, goes into the prompt)


SECTIONS: list[SectionDef] = [
    SectionDef("allergie", "Allergie e intolleranze", "48765-2", True, "ai",
               "allergie e intolleranze a farmaci, alimenti o altre sostanze (sostanza e reazione se scritta)"),
    SectionDef("anamnesi_familiare", "Anamnesi familiare", "10157-6", True, "ai",
               "malattie dei familiari (quale parente e quale malattia)"),
    SectionDef("problemi", "Problemi e diagnosi", "11450-4", True, "ai",
               "diagnosi e malattie del paziente dichiarate nel documento (anamnesi patologica, diagnosi, "
               "notizie cliniche, diagnosi di dimissione). NON i singoli reperti di un esame strumentale, "
               "NON le diagnosi sospette o da escludere"),
    SectionDef("terapie", "Terapie farmacologiche", "10160-0", True, "ai",
               "farmaci assunti o prescritti (nome del farmaco, dose e frequenza se scritte)"),
    SectionDef("procedure", "Trattamenti e procedure", "47519-4", True, "ai",
               "interventi chirurgici, procedure e trattamenti eseguiti (con data se scritta), compresi gli "
               "esiti di interventi citati nei referti"),
    SectionDef("indagini", "Indagini diagnostiche e di laboratorio", "30954-2", False, "rules"),
    SectionDef("parametri_vitali", "Parametri vitali", "8716-3", False, "rules"),
    SectionDef("visite_ricoveri", "Visite e ricoveri", "46240-8", False, "rules"),
    SectionDef("protesi_ausili", "Protesi, impianti e ausili", "46264-8", False, "ai",
               "protesi, impianti e dispositivi presenti nel paziente (pacemaker, stent, protesi articolari, "
               "clip, mezzi di sintesi, ausili)"),
    SectionDef("stile_di_vita", "Stile di vita", "29762-2", False, "ai",
               "fumo, alcol, attività fisica, alimentazione, sostanze"),
    SectionDef("gravidanze", "Gravidanze", "10162-6", False, "ai", "gravidanze, parti, aborti"),
    SectionDef("stato_paziente", "Stato del paziente", "47420-5", False, "ai",
               "autonomia, deambulazione, stato funzionale o cognitivo"),
    SectionDef("vaccinazioni", "Vaccinazioni", "11369-6", False, "ai", "vaccinazioni eseguite"),
    SectionDef("piani_di_cura", "Piani di cura", "18776-5", False, "ai",
               "controlli, follow-up, esami o visite consigliati, indicazioni terapeutiche alla dimissione"),
    SectionDef("esenzioni", "Esenzioni", "57827-8", False, "record"),
    SectionDef("donazione_organi", "Assenso/dissenso donazione organi", "42348-3", False, "record"),
]

BY_KEY = {s.key: s for s in SECTIONS}
AI_SECTIONS = [s for s in SECTIONS if s.filled_by == "ai"]
# Two calls per text: a small model asked for eleven lists at once forgets some (measured in eval/).
AI_GROUPS = [
    ["problemi", "allergie", "terapie", "procedure", "protesi_ausili"],
    ["anamnesi_familiare", "stile_di_vita", "stato_paziente", "gravidanze", "vaccinazioni", "piani_di_cura"],
]
