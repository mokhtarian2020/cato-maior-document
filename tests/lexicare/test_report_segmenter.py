# tests/test_report_segmenter.py
"""Report body and sentences for any layout (backend/core/report_segmenter.py). Each case is a
layout or PDF-extraction problem found in the real reports (IOS, Padovano, Santa Marina, lab)."""
from cmdoc.lexicare import report_segmenter as rs

IOS = """ROSSI MARIO 16/10/1949
REFERTO N. 2024000007
Radiologia
Direttore Tecnico: Dott. Mario Bianchi
Presidio Ospedaliero Via Roma, 20 - Cod
80038 - Pomigliano D'Arco (NA)
Tel. 081 1234567
Esami eseguiti presso IOS SPA Presidio Ospedaliero - Via Roma, 20
Data stampa:  16/02/2024
Pagina 1/2
Codice Fiscale: RSSMRA49R16G812N
Sesso: M
Quesito diagnostico:
follow-up nodulo
Prestazioni
TAC TORACE [10201] Classe dose: undefined
Referto
Fegato di volume regolare Ecostruttura disomogenea senza lesioni nodulari.
Cisti corticale renale a sn. Vescica distesa
Colecisti distesa alitiasica
Polmone: si segnala nodulo solido di 8 mm al segmento apicale del lobo superiore destro, a margini regolari, da
rivalutare.
ROSSI MARIO 16/10/1949
REFERTO N. 2024000007
Radiologia
Direttore Tecnico: Dott. Mario Bianchi
Presidio Ospedaliero Via Roma, 20 - Cod
Pagina 2/2
Esiti di sternotomia.
FIRMATO DA MEDICO RADIOLOGO
Dr. MARIO BIANCHI
"""


def test_ios_layout_body_request_and_page_header():
    seg = rs.segment(IOS)
    assert seg["sentences"] == [
        "Fegato di volume regolare", "Ecostruttura disomogenea senza lesioni nodulari.",
        "Cisti corticale renale a sn.", "Vescica distesa", "Colecisti distesa alitiasica",
        "Polmone: si segnala nodulo solido di 8 mm al segmento apicale del lobo superiore destro, a margini regolari, "
        "da rivalutare.",
        "Esiti di sternotomia."]
    assert "follow-up nodulo" in seg["request"]          # the request value on the next line is not a finding


def test_other_centre_layout():
    text = ("599472Rossi Anna185994^\nCe.d.i.to. S.r.l.\nCentro Diagnostico Esempio\nVia Nazionale 117\n"
            "Codice Fiscale : RSSNNA81A56F912W\nRADIOLOGIA\nEsami Refertati :\nMAMMOGRAFIA BILATERALE - Classe di dose:I\n"
            "MAMMOGRAFIA BILATERALE\nL' esame mammografico eseguito bilateralmente\nha mostrato:\n"
            "Bilateralmente non evidenza di microcalcificazioni.\nIl Radiologo\nProf. G. Bianchi\nN° iscr. Albo CE 2438\n")
    assert rs.sentences(text) == ["L' esame mammografico eseguito bilateralmente ha mostrato:",
                                  "Bilateralmente non evidenza di microcalcificazioni."]


def test_short_findings_and_wrapped_pieces_kept():
    assert rs.sentences("Radiologia\nReferto\nEdentulia\nEnterocele\nCarie in 27 e 43.\nCisti renale (Bosniak\nIIf).") == \
        ["Edentulia", "Enterocele", "Carie in 27 e 43.", "Cisti renale (Bosniak IIf)."]


def test_extraction_artefacts():
    assert rs.sentences("Referto\nNodulo al lobo sinistro.Tiroide aumentata.") == ["Nodulo al lobo sinistro.", "Tiroide aumentata."]
    assert rs.sentences("Referto\nBilateralmentenon visibilità di microcalcificazioni.") == \
        ["Bilateralmente non visibilità di microcalcificazioni."]
    assert rs.sentences("Referto\nAssenti alcuni elementi; residui radicolari di 13 e 24.") == \
        ["Assenti alcuni elementi;", "residui radicolari di 13 e 24."]
    assert rs.sentences("Fegato regolare. Radiologia Via F. Rossi, 20 - Di volume aumentato la prostata.") == \
        ["Fegato regolare.", "Di volume aumentato la prostata."]
    assert rs.sentences("Referto\nClasse di dose secondo l'art. 161 del D.Lgs. 101/2020: IV Esame eseguito senza mdc.") == \
        ["Esame eseguito senza mdc."]
    assert rs.sentences("Referto\nQuesito: enfisema polmonare. Enfisema centrolobulare.") == ["Enfisema centrolobulare."]


def test_eponyms_and_abbreviations_not_split():
    assert rs.sentences("Referto\nAnche di tipo 1A della classificazione di Graf.") == ["Anche di tipo 1A della classificazione di Graf."]
    assert rs.sentences("Referto\nCisti renale (Bosniak IIf) di 30 mm.") == ["Cisti renale (Bosniak IIf) di 30 mm."]
    assert rs.sentences("Referto\nEsame eseguito con campo (1,5\nTesla) e sequenze T2.") == ["Esame eseguito con campo (1,5 Tesla) e sequenze T2."]
