"""Every accepted format → text per page; refusals with a reason (SRS §4.3, PLAN §7)."""

import io
import zipfile

import pytest

from cmdoc.extract import DocumentError, check_request_limits, detect_format, extract
from tests.fixtures import synthetic as s


def test_real_type_comes_from_the_bytes():
    assert detect_format(s.discharge_pdf()) == "pdf"
    assert detect_format(s.cardio_docx()) == "docx"
    assert detect_format(s.lab_cda()) == "cda"
    assert detect_format(s.diabeto_png()) == "png"
    assert detect_format(s.eco_txt()) == "txt"


def test_refused_formats_say_why():
    with pytest.raises(DocumentError, match="Formato non ammesso"):
        detect_format(b"\x00\x01\x02 binary")
    with pytest.raises(DocumentError, match="CDA2"):
        detect_format(b"<?xml version='1.0'?><html/>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.txt", "x")
    with pytest.raises(DocumentError, match="DOCX"):
        detect_format(buf.getvalue())


def test_request_limits():
    one = ("a", b"x")
    check_request_limits([one, one, one])
    with pytest.raises(DocumentError, match="da 1 a 3"):
        check_request_limits([one] * 4)
    with pytest.raises(DocumentError, match="da 1 a 3"):
        check_request_limits([])
    with pytest.raises(DocumentError, match="10 MB"):
        check_request_limits([("a", b"x" * (10 * 1024 * 1024 + 1))])


def test_pdf_pages_keep_their_numbers():
    d = extract(s.discharge_pdf())
    assert [p.number for p in d.pages] == [1, 2]
    assert "Diagnosi di dimissione" in d.pages[1].text and "Diagnosi di dimissione" not in d.pages[0].text
    assert d.ocr_pages == []


def test_docx_text_in_order():
    d = extract(s.cardio_docx())
    assert d.format == "docx" and d.pages[0].number is None
    assert d.text.index("VISITA CARDIOLOGICA") < d.text.index("Controllo cardiologico")


def test_txt_legacy_encoding():
    d = extract(s.eco_txt())
    assert "Via biliare principale di calibro 9 mm." in d.text


def test_cda_header_and_sections():
    d = extract(s.lab_cda())
    assert d.header["codice_fiscale"] == s.CF_ANNA
    assert d.header["date"] == "05/05/2026"
    assert d.header["title"] == "Referto di Medicina di Laboratorio"
    assert d.pages[0].label == "sezione «Chimica clinica ed ematologia»"
    assert "Glucosio 142 mg/dL 70 - 110" in d.pages[0].text


def test_cda_refuses_entities_and_dtd():
    xxe = b"""<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>
<ClinicalDocument xmlns="urn:hl7-org:v3"><title>&e;</title></ClinicalDocument>"""
    with pytest.raises(DocumentError, match="DTD"):
        extract(xxe)


def test_image_ocr_and_exif_orientation():
    upright = extract(s.diabeto_png())
    rotated = extract(s.diabeto_png(rotate_exif=True))
    for d in (upright, rotated):
        assert d.ocr_pages == [1]
        assert "Metformina" in d.text and "diabete mellito" in d.text


def test_docx_zip_bomb_refused():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<w/>" + " " * 60_000_000)
    with pytest.raises(DocumentError, match="compresso anomalo"):
        extract(buf.getvalue())


def test_empty_text_refused():
    with pytest.raises(DocumentError):
        extract(b"   \n  ")
