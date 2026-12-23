"""Synthetic documents of invented patients, in every accepted format, generated at run time.

No real person: the names are invented and the birthplace code Z99x does not exist, so these
codici fiscali cannot belong to anyone. Used by the unit tests and by eval/ (known answers).
"""

from __future__ import annotations

import io

_ODD = {**{str(d): v for d, v in zip("0123456789", [1, 0, 5, 7, 9, 13, 15, 17, 19, 21])},
        **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                   [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]))}
_EVEN = {**{str(d): d for d in range(10)}, **{c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")}}


def _cf(first15: str) -> str:
    s = sum(_ODD[c] if i % 2 == 0 else _EVEN[c] for i, c in enumerate(first15))
    return first15 + chr(ord("A") + s % 26)


CF_ANNA = _cf("PRVNNA50A41Z999")      # PROVA ANNA, F, 01/01/1950, place Z999 (does not exist)
CF_MARIO = _cf("TSTMRA60E12Z998")     # TEST MARIO, M, 12/05/1960, place Z998 (does not exist)
CF_LUCA = _cf("CMPLCU45M10Z997")      # CAMPIONE LUCA, M, 10/08/1945, place Z997 (does not exist)

DISCHARGE_P1 = f"""AZIENDA OSPEDALIERA DI PROVA - U.O. MEDICINA INTERNA
LETTERA DI DIMISSIONE
Paziente: PROVA ANNA    C.F. {CF_ANNA}    Data di nascita: 01/01/1950
Ricovero dal 02/03/2026 al 10/03/2026

Anamnesi familiare: padre deceduto per infarto miocardico acuto; madre affetta da diabete mellito tipo 2.
Anamnesi fisiologica: ex fumatrice (20 sigarette al giorno fino al 2010). Non beve alcolici.
Allergie: allergia alla penicillina (orticaria). Intolleranza al lattosio.
Anamnesi patologica remota: ipertensione arteriosa in trattamento dal 2015. Diabete mellito tipo 2 dal 2018.
Colecistectomia laparoscopica nel 2012. Portatrice di protesi totale d'anca destra dal 2020.

Motivo del ricovero: dispnea ingravescente e febbre.
Esame obiettivo all'ingresso: PA 150/90 mmHg, FC 98 bpm, SpO2 91% in aria ambiente, temperatura 37,8 °C.
Peso 78 kg, altezza 165 cm.
Decorso clinico: all'ingresso eseguita radiografia del torace che mostrava addensamento basale destro.
Impostata terapia antibiotica con levofloxacina con progressivo miglioramento clinico."""

DISCHARGE_P2 = """Diagnosi di dimissione: polmonite comunitaria del lobo inferiore destro. Scompenso cardiaco lieve.
Sospetta BPCO da confermare con spirometria.

Terapia alla dimissione:
- Ramipril 5 mg 1 cp al mattino
- Metformina 1000 mg 1 cp due volte al giorno
- Furosemide 25 mg 1 cp al giorno
- Levofloxacina 500 mg 1 cp al giorno per altri 5 giorni

Si consiglia controllo ecocardiografico tra 3 mesi e spirometria.
Vaccinazione antinfluenzale eseguita il 15/10/2025.
Stato funzionale: autonoma nella deambulazione con bastone.

Napoli, 10/03/2026                                  Il medico: Dott. Esempio Medico"""

CARDIO_LINES = [
    "AMBULATORIO DI CARDIOLOGIA - CENTRO DI PROVA",
    "VISITA CARDIOLOGICA",
    "Data: 20/04/2026",
    f"Paziente: PROVA ANNA - C.F. {CF_ANNA}",
    "Anamnesi: nota ipertensione arteriosa e diabete mellito tipo 2. Allergia alla penicillina.",
    "Parametri: PA 135/80 mmHg, FC 72 bpm.",
    "ECG: ritmo sinusale, non alterazioni della ripolarizzazione.",
    "Ecocardiogramma: frazione di eiezione 55%, lieve insufficienza mitralica.",
    "Conclusioni: cardiopatia ipertensiva con lieve insufficienza mitralica.",
    "Terapia consigliata: proseguire Ramipril 5 mg al giorno; aggiungere Bisoprololo 1,25 mg al giorno.",
    "Controllo cardiologico tra 6 mesi.",
]

ECO_TXT = f"""CENTRO DIAGNOSTICO DI PROVA
ECOGRAFIA ADDOME COMPLETO
Data esame: 12/01/2026
Paziente: TEST MARIO   C.F. {CF_MARIO}

Fegato di dimensioni aumentate, diametro longitudinale del lobo destro 172 mm, ad ecostruttura diffusamente iperecogena come da steatosi.
Esiti di colecistectomia.
Via biliare principale di calibro 9 mm.
Milza di dimensioni nei limiti, diametro longitudinale 110 mm.
Reni in sede, di forma e dimensioni regolari.
Non versamento libero in addome.
"""

DIABETO_LINES = [
    "AMBULATORIO DI DIABETOLOGIA",
    "Visita del 03/02/2026",
    "Paziente: TEST MARIO",
    "Diagnosi: diabete mellito tipo 2 in discreto compenso.",
    "Emoglobina glicata 7,4 %.",
    "Peso 77 kg.",
    "Terapia: Metformina 1000 mg due volte al giorno.",
    "Fumatore di 10 sigarette al giorno.",
    "Prossimo controllo tra 4 mesi con esami ematochimici.",
]


# Third patient: the traps of a Patient Summary (denied allergy, non-smoker, negative family history,
# a diagnosis "da escludere", a stopped drug, devices).
PS_TXT = f"""PRONTO SOCCORSO - OSPEDALE DI PROVA
VERBALE DI PRONTO SOCCORSO
Data: 14/06/2026
Paziente: CAMPIONE LUCA   C.F. {CF_LUCA}

Anamnesi: nega allergie note. Non fumatore. Familiarità negativa per neoplasie.
Anamnesi patologica: fibrillazione atriale parossistica in terapia anticoagulante. Pregresso intervento di appendicectomia nel 1990. Portatore di pacemaker dal 2019.
Terapia domiciliare: Apixaban 5 mg 1 cp due volte al giorno; Bisoprololo 2,5 mg 1 cp al giorno. Warfarin sospeso nel 2019.
Esame obiettivo: PA 140/85 mmHg, FC 64 bpm, SpO2 97%, temperatura 36,6 °C.
Motivo dell'accesso: caduta accidentale con trauma al polso sinistro.
RX polso sinistro: frattura composta dell'epifisi distale del radio.
Diagnosi: frattura composta del radio distale sinistro. Da escludere lesione legamentosa associata.
Trattamento: confezionato apparecchio gessato antibrachiometacarpale.
Indicazioni: controllo ortopedico tra 7 giorni con RX di controllo. Proseguire terapia domiciliare.
"""

NEURO_LINES = [
    "AMBULATORIO DI NEUROLOGIA",
    "VISITA NEUROLOGICA",
    "Data: 01/07/2026",
    f"Paziente: CAMPIONE LUCA - C.F. {CF_LUCA}",
    "Anamnesi: riferita ipoacusia bilaterale, utilizza apparecchio acustico. Madre affetta da malattia di Alzheimer.",
    "Stile di vita sedentario; consumo di alcol occasionale.",
    "Esame neurologico: non deficit di forza, non segni di lato.",
    "Conclusioni: cefalea tensiva. Non elementi suggestivi per patologia neurologica centrale.",
    "Terapia: paracetamolo 1000 mg al bisogno.",
    "Vaccinazione anti-COVID-19 (terza dose) eseguita nel 2022.",
]


def ps_txt() -> bytes:
    return PS_TXT.encode("utf-8")


def neuro_docx() -> bytes:
    import docx

    d = docx.Document()
    for line in NEURO_LINES:
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def discharge_pdf() -> bytes:
    import fitz

    doc = fitz.open()
    for text in (DISCHARGE_P1, DISCHARGE_P2):
        page = doc.new_page(width=595, height=842)
        page.insert_textbox(fitz.Rect(40, 40, 555, 800), text, fontsize=9.5, fontname="helv")
    return doc.tobytes()


def cardio_docx() -> bytes:
    import docx

    d = docx.Document()
    for line in CARDIO_LINES:
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def lab_cda(when: str = "20260505083000+0200", glucose: str = "142", series: str | None = None,
            version: int | None = None, replaces: str | None = None) -> bytes:
    """when / glucose: later lab reports of the same patient (update rounds). series / version /
    replaces: the CDA identity (setId, versionNumber, relatedDocument RPLC) of a report and its versions."""
    oid = "2.16.840.1.113883.2.9.2.999.4.4"                      # test OID, not a real organisation
    ident = (f'<id root="{oid}" extension="{series}"/><setId root="{oid}" extension="{series}"/>'
             f'<versionNumber value="{version or 1}"/>' if series else "")
    if replaces:
        ident += (f'<relatedDocument typeCode="RPLC"><parentDocument><id root="{oid}" extension="{replaces}"/>'
                  f'<setId root="{oid}" extension="{replaces}"/></parentDocument></relatedDocument>')
    rows = [("Emoglobina", "11,2", "g/dL", "12,0 - 16,0"), ("Glucosio", glucose, "mg/dL", "70 - 110"),
            ("Creatinina", "1,1", "mg/dL", "0,5 - 1,0"), ("Potassio", "4,2", "mmol/L", "3,5 - 5,1")]
    trs = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{c}</td><td>{d}</td></tr>" for a, b, c, d in rows)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3">
  <code code="11502-2" codeSystem="2.16.840.1.113883.6.1" displayName="Referto di laboratorio"/>
  <title>Referto di Medicina di Laboratorio</title>{ident}
  <effectiveTime value="{when}"/>
  <recordTarget><patientRole>
    <id root="2.16.840.1.113883.2.9.4.3.2" extension="{CF_ANNA}"/>
    <patient><name><family>PROVA</family><given>ANNA</given></name></patient>
  </patientRole></recordTarget>
  <component><structuredBody>
    <component><section>
      <code code="18719-5" codeSystem="2.16.840.1.113883.6.1" displayName="Chimica clinica"/>
      <title>Chimica clinica ed ematologia</title>
      <text><table><thead><tr><th>Esame</th><th>Risultato</th><th>Unità</th><th>Riferimento</th></tr></thead>
      <tbody>{trs}</tbody></table></text>
    </section></component>
  </structuredBody></component>
</ClinicalDocument>""".encode()


def pdf_with_embedded_cda(cda: bytes, lines: list[str]) -> bytes:
    """A PDF with a text layer and the CDA attached, as FSE-style PDFs carry it."""
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(fitz.Rect(40, 40, 555, 800), "\n".join(lines), fontsize=10, fontname="helv")
    if cda:
        doc.embfile_add("referto.xml", cda)
    return doc.tobytes()


def diabeto_png(rotate_exif: bool = False) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 30)
    img = Image.new("RGB", (1700, 80 + 52 * len(DIABETO_LINES)), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(DIABETO_LINES):
        draw.text((60, 40 + 52 * i), line, fill="black", font=font)
    buf = io.BytesIO()
    if rotate_exif:                       # as a phone stores a portrait shot: pixels rotated, EXIF says so
        img = img.rotate(90, expand=True)
        exif = Image.Exif()
        exif[0x0112] = 6
        img.save(buf, format="PNG", exif=exif.tobytes())
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


def eco_txt() -> bytes:
    return ECO_TXT.encode("cp1252")      # legacy encoding on purpose
