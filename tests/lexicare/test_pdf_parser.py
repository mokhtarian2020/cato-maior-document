import pytest
import unittest
from unittest.mock import MagicMock, patch
from cmdoc.lexicare.pdf_parser import extract_exam_title, extract_metadata


class TestPdfParser(unittest.TestCase):

    def test_extract_exam_title_lab(self):
        # "EMOCROMO COMPLETO" normalizes to the canonical formal name
        text = "EMOCROMO COMPLETO\nGlobuli rossi: 4.5 M/uL (rif: 4.0-5.5)"
        self.assertEqual(extract_exam_title(text), "Esame Emocromocitometrico")

    def test_extract_exam_title_radiology_simple(self):
        text = "ECOGRAFIA ADDOME COMPLETO\nFegato di dimensioni nella norma."
        self.assertEqual(extract_exam_title(text), "Ecografia Addome Completo")

    def test_extract_exam_title_breast_axillary(self):
        # Simulate Gatta-style PDF: service list in header, real title near body
        text = (
            "Risonanza Magnetica ad alto campo 1,5 Tesla\n"
            "TC 3D multislices 16 strati\n"
            "Radiologia digitale diretta\n"
            "Mammografia digitale diretta\n"
            "Ecografia\n"
            "M.O.C. Dexa\n"
            "Ecocolor Doppler\n"
            "\n"
            "01/02/2024\n"
            "Murolo Luisa   anni 44\n"
            "\n"
            "ECOGRAFIA MAMMARIA E DELLE REGIONI ASCELLARI\n"
            "\n"
            "L'esame ecografico, eseguito con sonda lineare da 7-13 MHz, ha evidenziato:\n"
            "Si osserva una prevalenza quantitativa della componente ghiandolare rispetto alla componente adiposa.\n"
            "Non si apprezzano segni riferibili ad ectasia del sistema duttale.\n"
        )
        self.assertEqual(extract_exam_title(text), "Ecografia Mammaria E Ascellare")

    def test_extract_exam_title_multi_exam_picks_first(self):
        text = (
            "Centro Medico PALMA\n"
            "Ecocolordopplergrafia cardiaca\n"
            "Ventricolo sinistro di normali dimensioni.\n"
            "Ecocolordopplergrafia dei tronchi sovraortici\n"
            "Pervia la carotide comune bilateralmente.\n"
        )
        self.assertEqual(extract_exam_title(text), "Ecocolordopplergrafia Cardiaca")

    def test_extract_exam_title_eeg(self):
        text = "REFERTO ELETTROENCEFALOGRAMMA\nTracciato nella norma."
        self.assertEqual(extract_exam_title(text), "Elettroencefalogramma")

    def test_extract_exam_title_none_for_empty(self):
        self.assertIsNone(extract_exam_title(""))

    def test_patient_name_merged_line(self):
        """Regression: PyMuPDF merges 'Di Marzo Elisabetta' + 'data di nascita:...' on one line.
        Must NOT return 'La Presenza Di Alcune Zolle' from body text."""
        fake_text = (
            "Centro di Radiodiagnostica Medica Aprile S.r.l.\n"
            "Radiologia - Ecografia - Ecocolordoppler - MOC - TAC\n"
            "Via G. Donizetti, 20\n"
            "80048 SANT'ANASTASIA (NA)\n"
            "Tel. 0818971588\n"
            "Whatsapp 3314005590 www.centroaprile.it\n"
            "Di Marzo Elisabettadata di nascita:09/09/1983\n"
            "SANT'ANASTASIA 02/02/2024\n"
            "Esame :\n"
            "ECOGRAFIA MAMMELLA BILATERALEPresenza di impianto protesico bilaterale.\n"
            "Bilateralmente regolare rappresentazione della componente fibroghiandolare superficiale"
            " che appare ad ecostruttura finemente disomogenea per\n"
            "la presenza di alcune zolle miste ad aree di degenerazione adiposa.\n"
            "Si segnalano alcune ectasie duttali a sede retroareolare.\n"
            "Si consiglia controllo ecografico periodico.\n"
            "Il Radiologo\ndr Giuseppe de Magistris\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["patient_name"], "Di Marzo Elisabetta")
        self.assertNotIn("Presenza", result.get("patient_name") or "")

    def test_patient_name_ocr_with_page_separator(self):
        """Regression: OCR text starts with '--- PAGINA 1 ---' separator which
        must NOT be mistaken for an exam title (isupper() returns True for it)."""
        fake_text = (
            "\n"
            "--- PAGINA 1 ---\n"
            "Risonanza Magnetica ad alto campo 1,5 Tesla\n"
            "TC 3D multislices 16 strati\n"
            "Radiologia digitale diretta\n"
            "Radiologia pediatrica\n"
            ": ° . NA Mammografia digitale diretta\n"
            "centro diagnostico per immagini i\n"
            "Senologia\n"
            "Ortopantomografia digitale diretta\n"
            "Dentalscan\n"
            "Ecografia\n"
            "M.0.C. Dexa\n"
            "Ecocolor Doppler\n"
            "\n"
            "01/02/2024\n"
            "\n"
            "Cod.(1.846) Murolo Luisa anni 44 17/04/1979\n"
            "\n"
            "ECOGRAFIA MAMMARIA E DELLE REGIONI ASCELLARI\n"
            "\n"
            "L'esame ecografico, eseguito con sonda lineare da 7-13 MHz, ha evidenziato:\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["patient_name"], "Murolo Luisa")

    def test_patient_name_rx_report(self):
        """Regression: Gatta-style PDF with 'RX PIEDE SINISTRO' title (mixed case).
        'RX ' was missing from exam_kws, so exam_title_idx was never set and
        Pass 3 never ran, leaving patient_name as None."""
        fake_text = (
            "\n"
            "--- PAGINA 1 ---\n"
            "Risonanza Magnetica ad alto campo 1,5 Tesla\n"
            "TC 3D multislices 16 strati\n"
            "Radiologia digitale diretta\n"
            "Radiologia pediatrica\n"
            "Mammografia digitale diretta\n"
            "Senologia\n"
            "Ecografia\n"
            "\n"
            "20/03/2024\n"
            "\n"
            "Cod.(5.258) Cozzolino Mattia anni 23 27/01/2001\n"
            "\n"
            "RX PIEDE SINISTRO Classe di dose: I\n"
            "\n"
            "Alla base del I metatarso, nello spazio fra esso ed il II, si osserva piccolo elemento osseo.\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["patient_name"], "Cozzolino Mattia")

    # ─── extract_exam_title: nuclear / laterality regression ─────────────────────────

    def test_extract_exam_title_nuclear_pet_tc(self):
        """PET-TC CEREBRALE normalises to canonical 'PET-TC Cerebrale'."""
        text = (
            "Centro Medicina Nucleare\n"
            "\n"
            "PET-TC CEREBRALE\n"
            "\n"
            "L'esame è stato eseguito con radiofarmaco FDG.\n"
            "Si osserva una distribuzione regolare del tracciante in tutto il parenchima.\n"
        )
        self.assertEqual(extract_exam_title(text), "PET-TC Cerebrale")

    def test_extract_exam_title_nuclear_tomoscintigrafia(self):
        """Regression: TOMOSCINTIGRAFIA CEREBRALE must NOT produce 'Scintigrafia Cerebrale'.
        It must normalise to 'PET-TC Cerebrale' via _TITLE_NORMALIZATION."""
        text = (
            "Centro Medicina Nucleare\n"
            "\n"
            "TOMOSCINTIGRAFIA CEREBRALE\n"
            "\n"
            "Esame eseguito con radiofarmaco HMPAO marcato con Tc-99m.\n"
            "Si osserva una distribuzione uniforme del tracciante cerebrale.\n"
        )
        self.assertEqual(extract_exam_title(text), "PET-TC Cerebrale")

    def test_extract_exam_title_rx_with_laterality(self):
        """RX PIEDE SINISTRO — laterality suffix must be captured in the title."""
        text = (
            "Centro Radiologico\n"
            "\n"
            "RX PIEDE SINISTRO\n"
            "\n"
            "Alla base del I metatarso si osserva piccolo elemento osseo accessorio.\n"
            "Non si rilevano fratture recenti.\n"
        )
        title = extract_exam_title(text)
        self.assertIsNotNone(title)
        self.assertIn("SINISTRO", title.upper())

    # ─── extract_metadata: patient_name strategies ───────────────────────────────────

    def test_extract_metadata_patient_name_pass0_allcaps(self):
        """Pass 0: unlabeled ALL-CAPS 'NAME DD/MM/YYYY' on a single line (IOS-style).
        The birthdate on that same line must also be captured as birth_date."""
        fake_text = (
            "Istituto di Medicina Regionale\n"  # mixed-case: won't be captured by Pass 0
            "MALAMISURA ANTONIO 09/04/1945\n"
            "REFERTO N. 12345\n"
            "ESAME EMOCROMOCITOMETRICO\n"
            "Globuli rossi: 4.5 M/uL (rif: 4.0-5.5)\n"
            "Emoglobina: 13.2 g/dL (rif: 13.5-17.5)\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["patient_name"], "Malamisura Antonio")
        self.assertEqual(result["birth_date"], "09/04/1945")

    def test_extract_metadata_patient_name_sig(self):
        """Pass 1: 'Sig.ra <Name>' labeled pattern."""
        fake_text = (
            "Ambulatorio Medico Centro Sud\n"
            "Sig.ra Bianchi Anna\n"
            "Data: 05/03/2024\n"
            "ECOGRAFIA ADDOME COMPLETO\n"
            "Fegato di dimensioni nella norma, ecostruttura regolare.\n"
            "Non si rilevano lesioni focali.\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["patient_name"], "Bianchi Anna")

    def test_extract_metadata_paziente_with_parenthesized_date(self):
        """Regression: 'Paziente: Basso Maria (11/01/1944)' — the opening parenthesis
        must act as a name-end boundary (Pass 1), and the date in parentheses must
        be captured as birth_date."""
        fake_text = (
            "Centro Diagnostico\n"
            "Paziente: Basso Maria (11/01/1944)\n"
            "NAPOLI 15/05/2024\n"
            "ECOGRAFIA ADDOME COMPLETO\n"
            "Fegato di dimensioni nella norma, ecostruttura regolare.\n"
            "Non si rilevano lesioni focali epatiche.\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["patient_name"], "Basso Maria")
        self.assertEqual(result["birth_date"], "11/01/1944")

    # ─── extract_metadata: birth_date strategies ─────────────────────────────────────

    def test_extract_metadata_birth_date_labeled(self):
        """birth_date from 'Data di nascita: DD/MM/YYYY' explicit label."""
        fake_text = (
            "Clinica Medica Napoli\n"
            "Nome: Rossi Mario\n"
            "Data di nascita: 15/06/1975\n"
            "Data esame: 10/04/2024\n"
            "ESAME EMOCROMOCITOMETRICO\n"
            "Globuli rossi: 4.5 M/uL (rif: 4.0-5.5)\n"
            "Emoglobina: 13.8 g/dL (rif: 13.5-17.5)\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["birth_date"], "15/06/1975")

    def test_extract_metadata_birth_date_anni_inline(self):
        """birth_date from 'anni N DD/MM/YYYY' inline age context (Gatta-style)."""
        fake_text = (
            "Centro Radiologico Gatta\n"
            "12/04/2024\n"
            "Cod.(1.001) Verdi Giuseppe anni 45 10/09/1978\n"
            "ECOGRAFIA ADDOME COMPLETO\n"
            "Fegato di dimensioni nella norma, ecostruttura regolare.\n"
            "Non si rilevano lesioni focali.\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["birth_date"], "10/09/1978")

    # ─── extract_metadata: report_date strategy ──────────────────────────────────────

    def test_extract_metadata_report_date_city_format(self):
        """report_date from 'CITY DD/MM/YYYY' city-signature format."""
        fake_text = (
            "Centro Medico\n"
            "Paziente: Verdi Giuseppe\n"
            "SALERNO 14/06/2024\n"
            "ESAME EMOCROMOCITOMETRICO\n"
            "Globuli rossi: 4.5 M/uL (rif: 4.0-5.5)\n"
            "Emoglobina: 13.8 g/dL (rif: 13.5-17.5)\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["report_date"], "14/06/2024")

    # ─── extract_metadata: codice fiscale ────────────────────────────────────────────

    def test_extract_metadata_codice_fiscale(self):
        """CF extraction from 'C.F. <16-char code>' labeled pattern."""
        fake_text = (
            "Clinica Medica Roma\n"
            "Paziente: Esposito Luigi\n"
            "C.F. SPSLGU80A01H501B\n"
            "Data: 10/04/2024\n"
            "ESAME EMOCROMOCITOMETRICO\n"
            "Globuli rossi: 4.8 M/uL (rif: 4.0-5.5)\n"
            "Emoglobina: 14.2 g/dL (rif: 13.5-17.5)\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["codice_fiscale"], "SPSLGU80A01H501B")

    # ─── Full integration: real-PDF layout regressions ───────────────────────────────

    def test_extract_metadata_basso_maria_full(self):
        """Full integration — DI.SA.R. Salerno PET-TC layout (Basso Maria).
        Checks all four key fields: patient_name, birth_date, report_date, report_type."""
        fake_text = (
            "DI.SA.R. Diagnostica per Immagini Salerno\n"
            "Paziente: Basso Maria (11/01/1944)\n"
            "SALERNO 27/03/2024\n"
            "\n"
            "TOMOSCINTIGRAFIA CEREBRALE\n"
            "\n"
            "Esame eseguito con radiofarmaco HMPAO marcato con Tc-99m.\n"
            "Si osserva una distribuzione uniforme del tracciante in tutto il parenchima cerebrale.\n"
            "Non si evidenziano aree di ipocaptazione patologica.\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["patient_name"], "Basso Maria")
        self.assertEqual(result["birth_date"], "11/01/1944")
        self.assertEqual(result["report_date"], "27/03/2024")
        self.assertEqual(result["report_type"], "PET-TC Cerebrale")

    def test_extract_metadata_cozzolino_full(self):
        """Full integration — Gatta-style RX PIEDE SINISTRO layout (Cozzolino Mattia).
        Checks patient_name, birth_date (from anni inline), and report_type with laterality."""
        fake_text = (
            "\n"
            "--- PAGINA 1 ---\n"
            "Risonanza Magnetica ad alto campo 1,5 Tesla\n"
            "TC 3D multislices 16 strati\n"
            "Radiologia digitale diretta\n"
            "Radiologia pediatrica\n"
            "Mammografia digitale diretta\n"
            "Senologia\n"
            "Ecografia\n"
            "\n"
            "20/03/2024\n"
            "\n"
            "Cod.(5.258) Cozzolino Mattia anni 23 27/01/2001\n"
            "\n"
            "RX PIEDE SINISTRO Classe di dose: I\n"
            "\n"
            "Alla base del I metatarso, nello spazio fra esso ed il II, si osserva piccolo elemento osseo.\n"
            "Non si rilevano fratture ossee recenti.\n"
            "Conclusioni: quadro nella norma.\n"
            "Il Radiologo: Dr. Marco Rossi\n"
        )
        fake_doc = MagicMock()
        fake_doc.__iter__ = MagicMock(return_value=iter([]))
        with patch("cmdoc.lexicare.pdf_parser.extract_text_from_pdf",
                   return_value=(fake_text, fake_doc)):
            result = extract_metadata(b"fake_pdf_bytes")
        self.assertEqual(result["patient_name"], "Cozzolino Mattia")
        self.assertEqual(result["birth_date"], "27/01/2001")
        self.assertIsNotNone(result["report_type"])
        self.assertIn("SINISTRO", result["report_type"].upper())


if __name__ == "__main__":
    unittest.main()


# ── 2026-11-26: reports whose title is not among the known ones ────────────────
_HDR = "OSPEDALE SAN CARLO\nU.O. {u}\nPaziente: Mario Rossi\nData: 20/11/2026\n\n{t}\n\n{b}\n\nIl medico refertante\n"


def _title_and_category(text):
    from cmdoc.lexicare import pdf_parser as pp
    title = pp.extract_exam_title(text) or pp.UNCLASSIFIED_TITLE
    return title, pp.classify_report_type(text, title, category_hint=pp._category_from_title(title))


@pytest.mark.parametrize("unit,heading,body,title", [
    ("DERMATOLOGIA", "VISITA DERMATOLOGICA", "Nevi multipli al dorso.", "Visita dermatologica"),
    ("MEDICINA INTERNA", "LETTERA DI DIMISSIONE", "Diagnosi di dimissione: polmonite.", "Lettera di dimissione"),
    ("GASTROENTEROLOGIA", "BREATH TEST AL LATTOSIO", "Incremento di H2 di 45 ppm.", "Breath test al lattosio"),
    ("ORL", "ESAME AUDIOMETRICO TONALE", "Ipoacusia neurosensoriale lieve.", "Esame audiometrico tonale"),
])
def test_unknown_title_is_the_report_heading_with_the_descriptive_analysis(monkeypatch, unit, heading, body, title):
    from cmdoc.lexicare import pdf_parser as pp
    monkeypatch.setattr(pp, "_infer_title_with_ai", lambda text: None)
    assert _title_and_category(_HDR.format(u=unit, t=heading, b=body)) == (title, "radiology")


def test_report_without_a_heading_is_unclassified_and_never_compared(monkeypatch):
    from cmdoc.lexicare import pdf_parser as pp, rag_context
    monkeypatch.setattr(pp, "_infer_title_with_ai", lambda text: None)
    assert _title_and_category("Paziente: Mario Rossi\nQuadro stabile.\n")[0] == "Referto non classificato"
    assert not rag_context.is_relevant("Referto non classificato", "Referto non classificato")
    assert not rag_context.is_relevant("sconosciuto", "sconosciuto")
    assert rag_context.is_relevant("Visita dermatologica", "Visita dermatologica")
    assert not rag_context.is_relevant("Visita dermatologica", "Visita cardiologica")


def test_ai_title_is_kept_only_when_its_words_are_in_the_report():
    from cmdoc.lexicare import pdf_parser as pp
    assert not pp._title_words_in_text("Radiografia del torace", "Lettera di dimissione: polmonite comunitaria")
    assert pp._title_words_in_text("Elettrocardiogramma", "ECG: ritmo sinusale")
    assert pp._title_words_in_text("Risonanza Magnetica Encefalo", "RMN encefalo senza mdc")
