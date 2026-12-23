import fitz                            # PyMuPDF
import pytesseract
from pdf2image import convert_from_path
from io import BytesIO
import tempfile, os, re
import logging
from datetime import date as _date, timedelta as _timedelta


def _plausible_date(day, month, year, earliest_year: int) -> bool:
    """A real calendar date from 1 January of earliest_year up to today (+1 day for report time
    zones). Measured against today's date, never a fixed year: a fixed ceiling rejects every
    report once that year has passed (it did: "<= 2025" dropped all 2026 report dates)."""
    try:
        d = _date(int(year), int(month), int(day))
    except (TypeError, ValueError):
        return False
    return _date(earliest_year, 1, 1) <= d <= _date.today() + _timedelta(days=1)
import ollama

def compare_value_to_reference(value_str: str, reference_str: str) -> bool:
    """
    Returns True if value is outside the reference range.
    Handles numeric ranges (0 - 10), qualitative (ASSENTE), one-sided (< 100).
    """
    if not reference_str or not value_str:
        return False

    ref = reference_str.strip()
    val = value_str.strip()

    qualitative_normal = {'assente', 'assenti', 'negativo'}
    if ref.lower() in qualitative_normal:
        return val.lower() not in qualitative_normal

    try:
        numeric_val = float(val.replace(',', '.'))
    except ValueError:
        return False

    range_match = re.search(r'([0-9]+[.,]?[0-9]*)\s*[-–]\s*([0-9]+[.,]?[0-9]*)', ref)
    if range_match:
        lo = float(range_match.group(1).replace(',', '.'))
        hi = float(range_match.group(2).replace(',', '.'))
        lo, hi = min(lo, hi), max(lo, hi)          # some labs print the range reversed ("1.15 - 0.88")
        return numeric_val < lo or numeric_val > hi

    lt_match = re.search(r'<\s*([0-9]+[.,]?[0-9]*)', ref)
    if lt_match:
        return numeric_val >= float(lt_match.group(1).replace(',', '.'))

    gt_match = re.search(r'>\s*([0-9]+[.,]?[0-9]*)', ref)
    if gt_match:
        return numeric_val <= float(gt_match.group(1).replace(',', '.'))

    return False


def _parse_inline_row(remaining: str) -> dict | None:
    """
    Parse the rest of a line after the test name, e.g. "30 * mg/dl 0 - 10" or "ASSENTE mg/dl ASSENTE".
    Returns dict(value, unit, reference, abnormal) or None if no value found.
    """
    remaining = remaining.strip()
    if not remaining:
        return None

    unit_tokens = {
        'mg/dl', 'g/dl', 'eu/dl', 'leu/ul', 'mm3', '/mm3', '%',
        'ng/ml', 'mu/ml', 'ug/dl', 'meq/l', 'mmol/l', 'u/l', 'iu/l',
        'mg/l', 'g/l', 'ul', 'fl', 'pg',
        'ml/min', 'ml/min/1,73m2', 'ml/min/1.73m2', 'umol/l', 'µmol/l', 'mmol/mol',
        'u/ml', 'ui/l', 'ui/ml', 'iu/ml', '10^3/ul', '10^6/ul'
    }
    qualitative_values = {
        'assente', 'assenti', 'negativo', 'positivo', 'giallo', 'paglierino',
        'velato', 'limpido', 'torbido', 'normale', 'presente', 'presenti'
    }

    tokens = remaining.split()
    value = None
    abnormal = False
    unit = ''
    idx = 0

    # Leading asterisk (rare)
    if tokens and tokens[idx] == '*':
        abnormal = True
        idx += 1

    # First meaningful token = value
    if idx < len(tokens):
        tok = tokens[idx]
        if re.match(r'^[0-9]+[.,]?[0-9]*$', tok):
            value = tok
            idx += 1
        elif re.match(r'^[0-9]+[.,]?[0-9]*\*$', tok):
            # Asterisk glued directly onto the number, no space (e.g. "100*"),
            # as opposed to the separate-token case ("30 *") handled above/below.
            # Without this branch the value is stored as the literal string
            # "100*", which fails float() in any downstream numeric comparison.
            value = tok[:-1]
            abnormal = True
            idx += 1
        elif tok.lower() in qualitative_values:
            value = tok
            idx += 1
        else:
            value = tok
            idx += 1

    if value is None:
        return None

    # Asterisk immediately after value
    if idx < len(tokens) and tokens[idx] == '*':
        abnormal = True
        idx += 1

    # Next token: unit?
    if idx < len(tokens) and tokens[idx].lower() in unit_tokens:
        unit = tokens[idx]
        idx += 1

    reference = _normalize_reference(' '.join(tokens[idx:]))
    return {'value': value, 'abnormal': abnormal, 'unit': unit, 'reference': reference}


def _normalize_reference(reference: str) -> str:
    """'≥ 60' → '>= 60', '≤5' → '<= 5': the forms clinical_values reads as one-sided ranges."""
    ref = (reference or "").strip().replace("≥", ">=").replace("≤", "<=")
    return re.sub(r"^(<=|>=|<|>)\s*", r"\1 ", ref)


def _extract_column_format(
    lines: list[str],
    known_tests: list[str],
    exclude_patterns: list[str],
) -> dict:
    """
    Handle OCR multi-column PDFs: test names in one column block, values in another.
    Collects test names in document order, then values that appear AFTER the last
    test name, and maps them 1-to-1 positionally.
    """
    qualitative_tokens = {
        'assente', 'assenti', 'negativo', 'positivo', 'giallo', 'paglierino',
        'velato', 'limpido', 'torbido', 'presente', 'presenti', 'normale',
    }

    def _is_value(ls: str):
        """Return (ok, clean_value, abnormal) for a candidate value line."""
        abnormal = '*' in ls
        val = ls.replace('*', '').strip()
        if re.match(r'^[0-9]+[.,]?[0-9]*$', val):
            return True, val, abnormal
        words = val.lower().split()
        if words and all(w in qualitative_tokens for w in words):
            return True, val, abnormal
        return False, val, abnormal

    # Collect test names in document order (deduplicated, respecting exclusions)
    ordered_names: list[str] = []
    seen: set[str] = set()
    for line in lines:
        ls = line.strip()
        if not ls or any(re.search(p, ls, re.IGNORECASE) for p in exclude_patterns):
            continue
        for kt in known_tests:
            if ls.upper() == kt.upper() and kt.upper() not in seen:
                ordered_names.append(kt)
                seen.add(kt.upper())
                break

    if not ordered_names:
        return {}

    # Find line index of the last known test name
    last_test_idx = -1
    for i, line in enumerate(lines):
        ls = line.strip()
        if any(ls.upper() == kt.upper() for kt in known_tests):
            last_test_idx = i

    # Collect value lines that appear AFTER the last test name
    ordered_values: list[tuple[str, bool]] = []
    for i in range(last_test_idx + 1, len(lines)):
        ls = lines[i].strip()
        if not ls or any(re.search(p, ls, re.IGNORECASE) for p in exclude_patterns):
            continue
        if any(ls.upper() == kt.upper() for kt in known_tests):
            continue
        ok, val, abnormal = _is_value(ls)
        if ok:
            ordered_values.append((val, abnormal))

    if not ordered_values:
        return {}

    # Map 1:1 (take the smaller count so we don't mis-map extras)
    n = min(len(ordered_names), len(ordered_values))
    result: dict = {}
    for idx in range(n):
        test_name = ordered_names[idx]
        val, abnormal = ordered_values[idx]
        result[test_name] = {
            'value': val,
            'unit': '',
            'reference': '',
            'abnormal': abnormal,
            'type': 'column',
            'category': determine_test_category(test_name),
        }
    logger.info(f"Column-format parser: mapped {n} test(s) from {len(ordered_names)} names / {len(ordered_values)} values")
    return result


def extract_text_findings(text: str) -> dict:
    """
    Extract qualitative/descriptive findings not captured as structured lab values.
    Currently extracts: sedimento, aspetto (if abnormal).
    """
    findings = {}

    sed_match = re.search(
        r'SEDIMENTO\s*:\s*(.+?)(?:\n|fine referto|§S§|$)', text, re.IGNORECASE
    )
    if sed_match:
        val = sed_match.group(1).strip().strip('.,;')
        if val:
            findings['sedimento'] = val

    return findings

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Regex più robusto per il Codice Fiscale ---------------------------------
CF_RE = re.compile(
    r"""
    (?:
       (?:C(?:ODICE)?\s*F(?:ISCALE)?|CF|C\.F\.)     # etichette: Codice Fiscale, C.F., CF …
       [:.\s-]{0,5}                               # eventuali : . - o spazi
    )?                                            # l'etichetta può anche mancare
    ([A-Z]{6}\s*\d{2}\s*[A-Z]\s*\d{2}\s*[A-Z]\s*\d{3}\s*[A-Z])  # CF 16 car.
    """,
    re.I | re.X,
)

def extract_text_from_pdf(file_bytes: bytes) -> tuple[str, fitz.Document]:
    """Return full text and the opened PyMuPDF document."""
    logger.info("Opening PDF document")
    try:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
        text = "".join(p.get_text() for p in doc)
        logger.info(f"Extracted {len(text)} characters from PDF")

        # Use OCR if text is limited (< 100 characters)
        if len(text.strip()) < 100:
            logger.info("⚠️ Limited text detected, using OCR...")
            use_ocr = True
        else:
            use_ocr = os.getenv("ENABLE_OCR", "False").lower() == "true"
            if use_ocr:
                logger.info("OCR enabled by configuration")
                
        if use_ocr:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                tmp.write(file_bytes)
                tmp_path = tmp.name
                logger.info(f"Created temporary file for OCR: {tmp_path}")
                
            try:
                ocr_text = ""
                ocr_lang = os.getenv("PYTESSERACT_LANG", "ita")
                logger.info(f"Converting PDF to images for OCR with language: {ocr_lang}")
                images = convert_from_path(tmp_path, dpi=300)
                logger.info(f"Processing {len(images)} pages with OCR")
                
                for i, img in enumerate(images):
                    logger.info(f"Running OCR on page {i+1}")
                    page_text = pytesseract.image_to_string(img, lang=ocr_lang)
                    ocr_text += f"\n--- PAGINA {i+1} ---\n{page_text}"
                    
                # Use OCR text if it produced more content
                if len(ocr_text.strip()) > len(text.strip()):
                    text = ocr_text
                    logger.info("✅ OCR completed successfully (better than original text)")
                else:
                    logger.info("ℹ️ Using original text (better than OCR)")
            except Exception as e:
                logger.error(f"❌ OCR Error: {str(e)}")
            finally:
                logger.info("Cleaning up temporary file")
                os.remove(tmp_path)
    except Exception as e:
        logger.error(f"Error opening PDF document: {str(e)}")
        raise

    # Some PDF generators emit zero-width characters (ZWSP/ZWNJ/ZWJ/BOM) in place
    # of real spaces between every word, which silently breaks every downstream
    # word-boundary regex. Replace with a real space rather than dropping
    # outright, so words don't get glued together (e.g. "CARDIOTC").
    text = re.sub(r'[​‌‍﻿]', ' ', text)

    return text, doc

def find_cf(text: str, doc: fitz.Document) -> str | None:
    """Cerca CF in testo, metadata classici e XMP."""
    logger.info("Searching for Codice Fiscale in document")
    
    # Create sources list for searching
    sources = [text]
    
    # Add metadata values if available
    if hasattr(doc, "metadata") and doc.metadata:
        metadata_text = " ".join(str(v) for v in doc.metadata.values() if v)
        sources.append(metadata_text)
        logger.info(f"Added metadata to search sources: {metadata_text[:100]}...")
    
    # Try to access XMP metadata safely - different versions of PyMuPDF use different attribute names
    xmp_content = ""
    for attr_name in ["xmp_metadata", "xmp", "xmp_xml"]:
        if hasattr(doc, attr_name):
            xmp_value = getattr(doc, attr_name)
            if xmp_value:
                xmp_content = str(xmp_value)
                logger.info(f"Found XMP content using attribute '{attr_name}'")
                break
    
    if xmp_content:
        sources.append(xmp_content)
    
    # Normalizza il testo prima della ricerca (spazi, caratteri speciali)
    for src in sources:
        src = src.replace(" ", " ")  # normalizza spazi non-break
        src = src.replace("\n", " ")  # Sostituisce a capo con spazi
        
        m = CF_RE.search(src)
        if m:
            cf = re.sub(r"\s+", "", m.group(1).upper())  # togli spazi
            # Verifica che sia un CF valido con esattamente 16 caratteri
            if len(cf) == 16 and re.match(r"^[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]$", cf):
                return cf
                
    # Ricerca più aggressiva nel testo con pattern semplificato
    simple_cf_pattern = r"[A-Z]{6}\s*\d{2}\s*[A-Z]\s*\d{2}\s*[A-Z]\s*\d{3}\s*[A-Z]"
    for src in sources:
        matches = re.findall(simple_cf_pattern, src, re.I)
        for match in matches:
            cf = re.sub(r"\s+", "", match.upper())
            if len(cf) == 16:
                return cf

    # Additive fallback: omocodia-tolerant CF, anchored to a CF label.
    # In "omocodia" CFs some of the 7 numeric positions are replaced by the letters
    # L M N P Q R S T U V W X Y Z (e.g. "RSSMRA61H22H5LMR"). The strict \d{3}
    # patterns above miss these. We REQUIRE a "Codice Fiscale"/"C.F." label so this
    # looser shape can never match an ordinary 16-letter word.
    _omo = r"[0-9LMNPQRSTUVWXYZ]"
    omocodia_labeled = re.compile(
        r"(?:C(?:ODICE)?\s*F(?:ISCALE)?|CF|C\.F\.)[:.\s-]{0,5}"
        rf"([A-Z]{{6}}\s*{_omo}{{2}}\s*[A-Z]\s*{_omo}{{2}}\s*[A-Z]\s*{_omo}{{3}}\s*[A-Z])",
        re.I,
    )
    for src in sources:
        m = omocodia_labeled.search(src)
        if m:
            cf = re.sub(r"\s+", "", m.group(1).upper())
            if len(cf) == 16:
                return cf

    return None

# Canonical list the AI must choose from when regex matching fails.
# These are the OFFICIAL Italian medical exam names — no raw/variant forms.
_KNOWN_EXAM_TITLES = [
    # ── LABORATORY ────────────────────────────────────────────────────────────
    "Esame Chimico Fisico Delle Urine",
    "Esame Emocromocitometrico",
    "Esame Batteriologico Urine",
    "Esame Colturale Urine",
    "Chimica Clinica",
    "Coagulazione",
    "Profilo Lipidico",
    "Funzionalità Epatica",
    "Funzionalità Renale",
    "Elettroforesi Proteica Sierica",
    "Ormoni Tiroidei",
    "Markers Tumorali",
    "Sierologia",
    "Profilo Reumatologico",
    "Curva Da Carico Di Glucosio",
    "Tampone Faringeo",
    "Emocoltura",
    "Coprocultura",
    "Esame Parassitologico Feci",
    "Emogasanalisi",
    "Emogasanalisi Arteriosa",

    # ── CARDIOLOGY / VASCULAR ────────────────────────────────────────────────
    "Elettrocardiogramma",
    "Holter ECG 24 Ore",
    "Holter Pressorio 24 Ore",
    "Test Da Sforzo",
    "ECG Da Sforzo",
    "Ecocardiogramma",
    "Ecocardiogramma Da Sforzo",
    "Ecocardiogramma Transesofageo",
    "Coronarografia",
    "Ecocolordopplergrafia Cardiaca",
    "Ecocolordopplergrafia Dei Tronchi Sovraortici",
    "Ecocolordopplergrafia Degli Arti Inferiori Arteriosa",
    "Ecocolordopplergrafia Degli Arti Inferiori Venosa",
    "Ecocolordopplergrafia Degli Arti Superiori Arteriosa",
    "Ecocolordopplergrafia Degli Arti Superiori Venosa",
    "Ecocolordopplergrafia Dell'Aorta Addominale",
    "Ecocolordopplergrafia Delle Arterie Renali",
    "Ecocolordopplergrafia Delle Arterie Vertebrali",
    "Ecocolordopplergrafia Carotidi",
    "Tilt Test",

    # ── ULTRASOUND (ECOGRAFIA) ───────────────────────────────────────────────
    "Ecografia Addome Completo",
    "Ecografia Addome Superiore",
    "Ecografia Addome Inferiore",
    "Ecografia Mammaria",
    "Ecografia Mammaria E Ascellare",
    "Ecografia Mammaria E Delle Regioni Ascellari",
    "Ecografia Tiroide",
    "Ecografia Collo",
    "Ecografia Reni E Vescica",
    "Ecografia Pelvi",
    "Ecografia Pelvi Transvaginale",
    "Ecografia Prostata",
    "Ecografia Testicoli",
    "Ecografia Fegato",
    "Ecografia Ostetrica",
    "Ecografia Morfologica",
    "Ecografia Muscolo-Tendinea",

    # ── PLAIN X-RAY (RADIOGRAFIA) ────────────────────────────────────────────
    "Radiografia Del Torace",
    "Radiografia Dell'Addome",
    "Radiografia Della Colonna Vertebrale",
    "Radiografia Della Colonna Cervicale",
    "Radiografia Della Colonna Dorsale",
    "Radiografia Della Colonna Lombare",
    "Radiografia Del Bacino",
    "Radiografia Delle Anche",
    "Radiografia Del Ginocchio",
    "Radiografia Della Spalla",
    "Radiografia Del Polso",
    "Radiografia Della Caviglia",
    "Radiografia Del Piede",
    "Radiografia Del Cranio",
    "Radiografia Dei Seni Paranasali",

    # ── CT SCAN (TC/TAC) ─────────────────────────────────────────────────────
    "TC Addome",
    "TC Addome Completo",
    "TC Torace",
    "TC Collo",
    "TC Cranio",
    "TC Encefalo",
    "TC Colonna Vertebrale",
    "TC Rachide",
    "TC Bacino",
    "TC Pelvi",
    "TC Addome E Pelvi",
    "Angio-TC",
    "Angio-TC Polmonare",
    "Angio-TC Coronarica",

    # ── MRI (RISONANZA MAGNETICA) ────────────────────────────────────────────
    "Risonanza Magnetica Encefalo",
    "Risonanza Magnetica Colonna Vertebrale",
    "Risonanza Magnetica Rachide",
    "Risonanza Magnetica Midollo Spinale",
    "Risonanza Magnetica Collo",
    "Risonanza Magnetica Ginocchio",
    "Risonanza Magnetica Anca",
    "Risonanza Magnetica Spalla",
    "Risonanza Magnetica Polso",
    "Risonanza Magnetica Gomito",
    "Risonanza Magnetica Caviglia",
    "Risonanza Magnetica Addome",
    "Risonanza Magnetica Pelvi",
    "Risonanza Magnetica Fegato",
    "Risonanza Magnetica Seno",
    "Risonanza Magnetica Prostata",
    "Risonanza Magnetica Cardiaca",
    "Angio-RM",

    # ── MAMMOGRAPHY / BONE ───────────────────────────────────────────────────
    "Mammografia",
    "Mammografia Bilaterale",
    "Densitometria Ossea",
    "MOC",
    "Capillaroscopia",

    # ── NUCLEAR MEDICINE ─────────────────────────────────────────────────────
    "Scintigrafia Ossea",
    "Scintigrafia Tiroidea",
    "Scintigrafia Miocardica",
    "Scintigrafia Cerebrale",
    "Scintigrafia Renale",
    "Scintigrafia Polmonare",
    "Scintigrafia Paratiroidea",
    "PET-TC",
    "PET-TC Total Body",
    "PET-TC Cerebrale",
    "SPECT",
    "DaTscan",

    # ── NEUROLOGY / NEUROPHYSIOLOGY ──────────────────────────────────────────
    "Elettroencefalogramma",
    "Elettromiografia",
    "Potenziali Evocati Visivi",
    "Potenziali Evocati Uditivi",
    "Potenziali Evocati Somatosensoriali",
    "Doppler Transcranico",
    "Polisonnografia",
    "Elettronistagmografia",
    "Rachicentesi",
    "Esame Del Liquido Cerebrospinale",
    "DaTscan",

    # ── PULMONOLOGY ──────────────────────────────────────────────────────────
    "Spirometria",
    "Spirometria Con Test Di Broncodilatazione",
    "DLCO",
    "Pletismografia",
    "Test Di Metacolina",
    "Emogasanalisi Arteriosa",
    "Test Del Cammino 6 Minuti",

    # ── GASTROENTEROLOGY / ENDOSCOPY ────────────────────────────────────────
    "Esofagogastroduodenoscopia",
    "Gastroscopia",
    "Colonscopia",
    "Sigmoidoscopia",
    "Enteroscopia",
    "Ecoendoscopia",
    "ERCP",
    "Broncoscopia",
    "pH-Metria Esofagea",
    "Manometria Esofagea",
    "Test Respiro Urea",
    "Capsula Endoscopica",

    # ── OPHTHALMOLOGY ────────────────────────────────────────────────────────
    "Esame Del Fondo Oculare",
    "Campo Visivo",
    "OCT Macula",
    "OCT Nervo Ottico",
    "Tonometria Oculare",
    "Fluorangiografia Retinica",
    "Topografia Corneale",
    "Pachimetria Corneale",

    # ── ENT ──────────────────────────────────────────────────────────────────
    "Audiometria Tonale Liminare",
    "Audiometria Vocale",
    "Impedenzometria",
    "Videolaringoscopia",
    "Laringoscopia",
    "Vestibulometria",
    "Nasofibroscopia",

    # ── GYNECOLOGY / OBSTETRICS ──────────────────────────────────────────────
    "Pap Test",
    "Test HPV",
    "Colposcopia",
    "Isteroscopia",
    "Cardiotocografia",
    "Amniocentesi",

    # ── UROLOGY ──────────────────────────────────────────────────────────────
    "Cistoscopia",
    "Biopsia Prostatica",
    "Uroflussometria",
    "Urodinamica",

    # ── DERMATOLOGY / ALLERGY ────────────────────────────────────────────────
    "Dermatoscopia",
    "Patch Test",
    "Prick Test",
    "RAST",

    # ── PATHOLOGY / HISTOLOGY ────────────────────────────────────────────────
    "Esame Istologico",
    "Esame Citologico",
    "Biopsia",
    "Agobiopsia",
    "Biopsia Epatica",
    "Biopsia Linfonodale",
    "Biopsia Cutanea",
    "Immunoistochimica",
    "Anatomia Patologica",

    # ── ORTHOPEDICS / RHEUMATOLOGY ──────────────────────────────────────────
    "Artroscopia",
    "Artrografia",
    "Artrocentesi",
]


# Maps raw/variant titles extracted from PDF text → canonical official names.
# Keys are uppercase substrings to match against the extracted title (also uppercased).
_TITLE_NORMALIZATION: dict[str, str] = {
    # Chest X-ray variants
    "TORACE CON PROIEZIONE":            "Radiografia Del Torace",
    "TORACE IN DUE PROIEZIONI":         "Radiografia Del Torace",
    "TORACE IN PROIEZIONE":             "Radiografia Del Torace",
    "RX TORACE":                        "Radiografia Del Torace",
    "RADIOGRAFIA DEL TORACE":           "Radiografia Del Torace",
    "RADIOGRAFIA TORACE":               "Radiografia Del Torace",
    # Spine
    "COLONNA CON PROIEZIONE":           "Radiografia Della Colonna Vertebrale",
    "RX COLONNA":                       "Radiografia Della Colonna Vertebrale",
    "COLONNA VERTEBRALE CON PROIEZIONE":"Radiografia Della Colonna Vertebrale",
    # Abdomen
    "ADDOME CON PROIEZIONE":            "Radiografia Dell'Addome",
    "RX ADDOME":                        "Radiografia Dell'Addome",
    # Pelvis / hip
    "BACINO CON PROIEZIONE":            "Radiografia Del Bacino",
    "RX BACINO":                        "Radiografia Del Bacino",
    # CBC
    "ESAME EMOCROMOCITOMETRICO":        "Esame Emocromocitometrico",
    "EMOCROMO COMPLETO":                "Esame Emocromocitometrico",
    "EMOCROMO":                         "Esame Emocromocitometrico",
    # Urine
    "ESAME CHIMICO FISICO DELLE URINE": "Esame Chimico Fisico Delle Urine",
    "ESAME URINE":                      "Esame Chimico Fisico Delle Urine",
    "ANALISI DELLE URINE":              "Esame Chimico Fisico Delle Urine",
    # Blood chemistry
    "CHIMICA CLINICA":                  "Chimica Clinica",
    "BIOCHIMICA":                       "Chimica Clinica",
    # Coagulation
    "COAGULAZIONE":                     "Coagulazione",
    # Ultrasound abdomen
    "ECOGRAFIA ADDOME COMPLETO":        "Ecografia Addome Completo",
    "ECOGRAFIA ADDOMINALE":             "Ecografia Addome Completo",
    "ECOGRAFIA DELL'ADDOME":            "Ecografia Addome Completo",
    # Thyroid ultrasound
    "ECOGRAFIA TIROIDE":                "Ecografia Tiroide",
    "ECOGRAFIA TIROIDEA":               "Ecografia Tiroide",
    # Breast ultrasound
    "ECOGRAFIA MAMMARIA E DELLE REGIONI ASCELLARI": "Ecografia Mammaria E Ascellare",
    "ECOGRAFIA MAMMARIA E ASCELLARE":   "Ecografia Mammaria E Ascellare",
    "ECOGRAFIA MAMMARIA":               "Ecografia Mammaria",
    "ECOGRAFIA MAMMARIE":               "Ecografia Mammaria",
    # Pelvis ultrasound
    "ECOGRAFIA PELVI":                  "Ecografia Pelvi",
    "ECOGRAFIA PELVICA":                "Ecografia Pelvi",
    # Kidney/bladder
    "ECOGRAFIA RENI":                   "Ecografia Reni E Vescica",
    "ECOGRAFIA VIE URINARIE":           "Ecografia Reni E Vescica",
    # Carotid/vascular Doppler
    "ECOCOLORDOPPLERGRAFIA CARDIACA":                        "Ecocolordopplergrafia Cardiaca",
    "ECOCOLORDOPPLER CARDIACO":                              "Ecocolordopplergrafia Cardiaca",
    "ECOCARDIOGRAFIA":                                       "Ecocardiogramma",
    "ECOCOLORDOPPLERGRAFIA TRONCHI":                         "Ecocolordopplergrafia Dei Tronchi Sovraortici",
    "ECOCOLORDOPPLER TRONCHI":                               "Ecocolordopplergrafia Dei Tronchi Sovraortici",
    "TRONCHI SOVRAORTICI":                                   "Ecocolordopplergrafia Dei Tronchi Sovraortici",
    "ECOCOLORDOPPLERGRAFIA ARTI INFERIORI ARTERIOSA":        "Ecocolordopplergrafia Degli Arti Inferiori Arteriosa",
    "ECOCOLORDOPPLERGRAFIA ARTI INFERIORI VENOSA":           "Ecocolordopplergrafia Degli Arti Inferiori Venosa",
    "ECOCOLORDOPPLERGRAFIA DEGLI ARTI INFERIORI ARTERIOSA":  "Ecocolordopplergrafia Degli Arti Inferiori Arteriosa",
    "ECOCOLORDOPPLERGRAFIA DEGLI ARTI INFERIORI VENOSA":     "Ecocolordopplergrafia Degli Arti Inferiori Venosa",
    "ECOCOLORDOPPLERGRAFIA DEGLI ARTI SUPERIORI ARTERIOSA":  "Ecocolordopplergrafia Degli Arti Superiori Arteriosa",
    "ECOCOLORDOPPLERGRAFIA DEGLI ARTI SUPERIORI VENOSA":     "Ecocolordopplergrafia Degli Arti Superiori Venosa",
    "ECOCOLORDOPPLERGRAFIA CAROTIDI":                        "Ecocolordopplergrafia Carotidi",
    # Echocardiogram
    "ECOCARDIOGRAMMA":                  "Ecocardiogramma",
    # ECG
    "ELETTROCARDIOGRAMMA":              "Elettrocardiogramma",
    "ECG":                              "Elettrocardiogramma",
    "HOLTER ECG":                       "Holter ECG",
    # CT scan
    "TC ADDOME COMPLETO SENZA M.D.C.":  "TC Addome Completo",
    "TC ADDOME COMPLETO CON E SENZA M.D.C.": "TC Addome Completo",
    "TC ADDOME COMPLETO CON M.D.C.":    "TC Addome Completo",
    "TC ADDOME COMPLETO":               "TC Addome Completo",
    "TAC ADDOME COMPLETO":              "TC Addome Completo",
    "TC ADDOME":                        "TC Addome",
    "TAC ADDOME":                       "TC Addome",
    "TC TORACE":                        "TC Torace",
    "TAC TORACE":                       "TC Torace",
    "TC CRANIO":                        "TC Cranio",
    "TAC CRANIO":                       "TC Cranio",
    "TC ENCEFALO":                      "TC Encefalo",
    "TAC ENCEFALO":                     "TC Encefalo",
    "TC RACHIDE":                       "TC Rachide",
    "TAC RACHIDE":                      "TC Rachide",
    "TC PELVI":                         "TC Pelvi",
    "TAC PELVI":                        "TC Pelvi",
    "TC BACINO":                        "TC Bacino",
    "TAC BACINO":                       "TC Bacino",
    "ANGIO TC":                         "Angio-TC",
    "ANGIOTAC":                         "Angio-TC",
    # MRI
    "RISONANZA MAGNETICA ENCEFALO":     "Risonanza Magnetica Encefalo",
    "RM ENCEFALO":                      "Risonanza Magnetica Encefalo",
    "RISONANZA MAGNETICA COLONNA":      "Risonanza Magnetica Colonna Vertebrale",
    "RISONANZA MAGNETICA RACHIDE":      "Risonanza Magnetica Rachide",
    "RM COLONNA":                       "Risonanza Magnetica Colonna Vertebrale",
    "RISONANZA MAGNETICA GINOCCHIO":    "Risonanza Magnetica Ginocchio",
    "RM GINOCCHIO":                     "Risonanza Magnetica Ginocchio",
    "RISONANZA MAGNETICA SPALLA":       "Risonanza Magnetica Spalla",
    "RM SPALLA":                        "Risonanza Magnetica Spalla",
    "RISONANZA MAGNETICA PELVI":        "Risonanza Magnetica Pelvi",
    "RM PELVI":                         "Risonanza Magnetica Pelvi",
    "RISONANZA MAGNETICA ADDOME":       "Risonanza Magnetica Addome",
    "RM ADDOME":                        "Risonanza Magnetica Addome",
    # Mammography
    "MAMMOGRAFIA BILATERALE":           "Mammografia Bilaterale",
    "MAMMOGRAFIA":                      "Mammografia",
    # Bone density
    "DENSITOMETRIA OSSEA":              "Densitometria Ossea",
    "MOC DEXA":                         "MOC",
    "MOC DXA":                          "MOC",
    "MOC COLONNA":                      "MOC",
    "MOC":                              "MOC",
    "MINERALOMETRIA OSSEA":             "Densitometria Ossea",
    "CAPILLAROSCOPIA":                  "Capillaroscopia",
    # Cardiology functional
    "ELETTROCARDIOGRAMMA":              "Elettrocardiogramma",
    "ECG A RIPOSO":                     "Elettrocardiogramma",
    "ECG DA SFORZO":                    "ECG Da Sforzo",
    "TEST DA SFORZO":                   "Test Da Sforzo",
    "TEST DI SFORZO":                   "Test Da Sforzo",
    "HOLTER ECG 24":                    "Holter ECG 24 Ore",
    "HOLTER ECG 48":                    "Holter ECG 24 Ore",
    "HOLTER CARDIACO":                  "Holter ECG 24 Ore",
    "HOLTER PRESSORIO":                 "Holter Pressorio 24 Ore",
    "MONITORAGGIO PRESSORIO":           "Holter Pressorio 24 Ore",
    "TILT TEST":                        "Tilt Test",
    "TILT TABLE":                       "Tilt Test",
    # Neurology
    "ELETTROENCEFALOGRAMMA":            "Elettroencefalogramma",
    "EEG":                              "Elettroencefalogramma",
    "ELETTROMIOGRAFIA":                 "Elettromiografia",
    "POTENZIALI EVOCATI VISIVI":        "Potenziali Evocati Visivi",
    "POTENZIALI EVOCATI ACUSTICI":      "Potenziali Evocati Uditivi",
    "POTENZIALI EVOCATI UDITIVI":       "Potenziali Evocati Uditivi",
    "POTENZIALI EVOCATI SOMATOSENS":    "Potenziali Evocati Somatosensoriali",
    "DOPPLER TRANSCRANICO":             "Doppler Transcranico",
    "POLISONNOGRAFIA":                  "Polisonnografia",
    "STUDIO DEL SONNO":                 "Polisonnografia",
    # Pulmonology
    "SPIROMETRIA CON TEST DI BRONCO":   "Spirometria Con Test Di Broncodilatazione",
    "SPIROMETRIA":                      "Spirometria",
    "EMOGASANALISI ARTERIOSA":          "Emogasanalisi Arteriosa",
    "EMOGASANALISI":                    "Emogasanalisi",
    "TEST DEL CAMMINO":                 "Test Del Cammino 6 Minuti",
    # Gastroenterology / endoscopy
    "ESOFAGOGASTRODUODENOSCOPIA":       "Esofagogastroduodenoscopia",
    "GASTROSCOPIA":                     "Gastroscopia",
    "COLONSCOPIA VIRTUALE":             "Colonscopia",
    "COLONSCOPIA":                      "Colonscopia",
    "SIGMOIDOSCOPIA":                   "Sigmoidoscopia",
    "RETTOSCOPIA":                      "Sigmoidoscopia",
    "BRONCOSCOPIA":                     "Broncoscopia",
    "FIBROBRONCOSCOPIA":                "Broncoscopia",
    "PH-METRIA ESOFAGEA":               "pH-Metria Esofagea",
    "PH METRIA":                        "pH-Metria Esofagea",
    "MANOMETRIA ESOFAGEA":              "Manometria Esofagea",
    "TEST RESPIRO UREA":                "Test Respiro Urea",
    "TEST DEL RESPIRO":                 "Test Respiro Urea",
    "CAPSULA ENDOSCOPICA":              "Capsula Endoscopica",
    # Ophthalmology
    "FONDO OCULARE":                    "Esame Del Fondo Oculare",
    "FONDO DELL'OCCHIO":                "Esame Del Fondo Oculare",
    "FUNDUS OCULI":                     "Esame Del Fondo Oculare",
    "CAMPO VISIVO":                     "Campo Visivo",
    "OCT MACULA":                       "OCT Macula",
    "OCT NERVO OTTICO":                 "OCT Nervo Ottico",
    "OCT PAPILLA":                      "OCT Nervo Ottico",
    "TOMOGRAFIA A COERENZA OTTICA":     "OCT Macula",
    "TONOMETRIA OCULARE":               "Tonometria Oculare",
    "FLUORANGIOGRAFIA":                 "Fluorangiografia Retinica",
    "PACHIMETRIA":                      "Pachimetria Corneale",
    "TOPOGRAFIA CORNEALE":              "Topografia Corneale",
    # ENT
    "AUDIOMETRIA TONALE":               "Audiometria Tonale Liminare",
    "AUDIOMETRIA VOCALE":               "Audiometria Vocale",
    "AUDIOMETRIA":                      "Audiometria Tonale Liminare",
    "IMPEDENZOMETRIA":                  "Impedenzometria",
    "VIDEOLARINGOSCOPIA":               "Videolaringoscopia",
    "LARINGOSCOPIA":                    "Laringoscopia",
    "VESTIBULOMETRIA":                  "Vestibulometria",
    "NASOFIBROSCOPIA":                  "Nasofibroscopia",
    # Gynecology
    "PAP TEST":                         "Pap Test",
    "TEST HPV":                         "Test HPV",
    "COLPOSCOPIA":                      "Colposcopia",
    "ISTEROSCOPIA":                     "Isteroscopia",
    "CARDIOTOCOGRAFIA":                 "Cardiotocografia",
    "AMNIOCENTESI":                     "Amniocentesi",
    # Urology
    "CISTOSCOPIA":                      "Cistoscopia",
    "BIOPSIA PROSTATICA":               "Biopsia Prostatica",
    "UROFLUSSOMETRIA":                  "Uroflussometria",
    "URODINAMICA":                      "Urodinamica",
    # Nuclear medicine
    "PET/TC":                           "PET-TC",
    "PET-TC TOTAL BODY":                "PET-TC Total Body",
    "PET TC TOTAL BODY":                "PET-TC Total Body",
    "PET/TC TOTAL BODY":                "PET-TC Total Body",
    "PET-TC CEREBRALE":                 "PET-TC Cerebrale",
    "TOMOSCINTIGRAFIA CEREBRALE":       "PET-TC Cerebrale",
    "TOMOSCINTIGRAFIA":                 "Scintigrafia",
    "PET":                              "PET-TC",
    "SCINTIGRAFIA MIOCARDICA":          "Scintigrafia Miocardica",
    "SCINTIGRAFIA OSSEA":               "Scintigrafia Ossea",
    "SCINTIGRAFIA TIROIDEA":            "Scintigrafia Tiroidea",
    "SCINTIGRAFIA CEREBRALE":           "Scintigrafia Cerebrale",
    "SCINTIGRAFIA RENALE":              "Scintigrafia Renale",
    "SCINTIGRAFIA":                     "Scintigrafia Ossea",
    "SPECT CEREBRALE":                  "SPECT",
    "SPECT":                            "SPECT",
    # Dermatology / allergy
    "DERMATOSCOPIA":                    "Dermatoscopia",
    "PATCH TEST":                       "Patch Test",
    "PRICK TEST":                       "Prick Test",
    "RAST":                             "RAST",
    # Pathology
    "ESAME ISTOLOGICO":                 "Esame Istologico",
    "ESAME CITOLOGICO":                 "Esame Citologico",
    "BIOPSIA RENALE":                   "Biopsia",
    "BIOPSIA VESCICALE":                "Biopsia",
    "BIOPSIA EPATICA":                  "Biopsia Epatica",
    "BIOPSIA LINFONODALE":              "Biopsia Linfonodale",
    "BIOPSIA CUTANEA":                  "Biopsia Cutanea",
    "AGOBIOPSIA ECO-GUIDATA":           "Agobiopsia",
    "AGOBIOPSIA":                       "Agobiopsia",
    "BIOPSIA":                          "Biopsia",
    "IMMUNOISTOCHIMICA":                "Immunoistochimica",
    "ANATOMIA PATOLOGICA":              "Anatomia Patologica",
    "ANATOMO PATOLOGICO":               "Anatomia Patologica",
    "ESAME ANATOMO PATOLOGICO":         "Anatomia Patologica",

    # Laboratory additions
    "ELETTROFORESI PROTEICA SIERICA":   "Elettroforesi Proteica Sierica",
    "ELETTROFORESI PROTEICA":           "Elettroforesi Proteica Sierica",
    "ELETTROFORESI DELLE PROTEINE":     "Elettroforesi Proteica Sierica",
    "ESAME COLTURALE URINE":            "Esame Colturale Urine",
    "URINOCOLTURA":                     "Esame Colturale Urine",
    "TAMPONE FARINGEO":                 "Tampone Faringeo",
    "TAMPONE NASO-FARINGEO":            "Tampone Faringeo",
    "EMOCOLTURA":                       "Emocoltura",
    "COPROCULTURA":                     "Coprocultura",
    "ESAME COPROCULTURALE":             "Coprocultura",
    "ESAME PARASSITOLOGICO FECI":       "Esame Parassitologico Feci",
    "CURVA DA CARICO DI GLUCOSIO":      "Curva Da Carico Di Glucosio",
    "CURVA GLICEMICA":                  "Curva Da Carico Di Glucosio",
    "OGTT":                             "Curva Da Carico Di Glucosio",
    "PROFILO REUMATOLOGICO":            "Profilo Reumatologico",

    # Cardiology additions
    "CORONAROGRAFIA":                   "Coronarografia",
    "CATETERISMO CARDIACO":             "Coronarografia",
    "ECOCARDIOGRAMMA DA SFORZO":        "Ecocardiogramma Da Sforzo",
    "ECOCARDIOGRAMMA STRESS":           "Ecocardiogramma Da Sforzo",
    "ECOCARDIOGRAMMA TRANSESOFAGEO":    "Ecocardiogramma Transesofageo",
    "TEE":                              "Ecocardiogramma Transesofageo",
    "ECOCOLORDOPPLERGRAFIA ARTERIE VERTEBRALI": "Ecocolordopplergrafia Delle Arterie Vertebrali",

    # CT additions
    "TC COLLO":                         "TC Collo",
    "TAC COLLO":                        "TC Collo",
    "ANGIO-TC POLMONARE":               "Angio-TC Polmonare",
    "ANGIO TC POLMONARE":               "Angio-TC Polmonare",
    "ANGIO-TC CORONARICA":              "Angio-TC Coronarica",
    "CORONARO-TC":                      "Angio-TC Coronarica",
    "CORONARO TC":                      "Angio-TC Coronarica",

    # MRI additions
    "RISONANZA MAGNETICA MIDOLLO SPINALE":  "Risonanza Magnetica Midollo Spinale",
    "RM MIDOLLO SPINALE":               "Risonanza Magnetica Midollo Spinale",
    "RISONANZA MAGNETICA COLLO":        "Risonanza Magnetica Collo",
    "RM COLLO":                         "Risonanza Magnetica Collo",
    "RISONANZA MAGNETICA ANCA":         "Risonanza Magnetica Anca",
    "RM ANCA":                          "Risonanza Magnetica Anca",
    "RISONANZA MAGNETICA POLSO":        "Risonanza Magnetica Polso",
    "RM POLSO":                         "Risonanza Magnetica Polso",
    "RISONANZA MAGNETICA GOMITO":       "Risonanza Magnetica Gomito",
    "RM GOMITO":                        "Risonanza Magnetica Gomito",
    "RISONANZA MAGNETICA CAVIGLIA":     "Risonanza Magnetica Caviglia",
    "RM CAVIGLIA":                      "Risonanza Magnetica Caviglia",
    "RISONANZA MAGNETICA SENO":         "Risonanza Magnetica Seno",
    "RM SENO":                          "Risonanza Magnetica Seno",
    "RM MAMMELLA":                      "Risonanza Magnetica Seno",
    "RISONANZA MAGNETICA PROSTATA":     "Risonanza Magnetica Prostata",
    "RM PROSTATA":                      "Risonanza Magnetica Prostata",
    "RISONANZA MAGNETICA FEGATO":       "Risonanza Magnetica Fegato",
    "RM FEGATO":                        "Risonanza Magnetica Fegato",
    "ANGIO-RM":                         "Angio-RM",
    "ANGIO RM":                         "Angio-RM",
    "ANGIORISONANZA":                   "Angio-RM",

    # Pulmonology additions
    "DLCO":                             "DLCO",
    "DIFFUSIONE DEL CO":                "DLCO",
    "DIFFUSIONE ALVEOLO-CAPILLARE":     "DLCO",
    "PLETISMOGRAFIA CORPOREA":          "Pletismografia",
    "PLETISMOGRAFIA":                   "Pletismografia",
    "TEST DI METACOLINA":               "Test Di Metacolina",
    "TEST DI BRONCOPROVOCAZIONE":       "Test Di Metacolina",
    "TEST ALLA METACOLINA":             "Test Di Metacolina",

    # Gastroenterology additions
    "ECOENDOSCOPIA":                    "Ecoendoscopia",
    "ECO-ENDOSCOPIA":                   "Ecoendoscopia",
    "ENDOSONOGRAFIA":                   "Ecoendoscopia",
    "ERCP":                             "ERCP",
    "COLANGIO-PANCREATOGRAFIA RETROGRADA": "ERCP",
    "ENTEROSCOPIA":                     "Enteroscopia",
    "ENTEROSCOPIA A DOPPIO PALLONE":    "Enteroscopia",

    # Neurology additions
    "RACHICENTESI":                     "Rachicentesi",
    "PUNTURA LOMBARE":                  "Rachicentesi",
    "ESAME DEL LIQUIDO CEREBROSPINALE": "Esame Del Liquido Cerebrospinale",
    "ESAME LIQUOR":                     "Esame Del Liquido Cerebrospinale",
    "LIQUIDO CEFALORACHIDIANO":         "Esame Del Liquido Cerebrospinale",
    "DATSCAN":                          "DaTscan",
    "DAT-SCAN":                         "DaTscan",
    "ELETTRONISTAGMOGRAFIA":            "Elettronistagmografia",
    "ENG":                              "Elettronistagmografia",

    # Nuclear medicine additions
    "SCINTIGRAFIA POLMONARE":           "Scintigrafia Polmonare",
    "SCINTIGRAFIA PARATIROIDEA":        "Scintigrafia Paratiroidea",

    # Orthopedics additions
    "ARTROSCOPIA":                      "Artroscopia",
    "ARTROGRAFIA":                      "Artrografia",
    "ARTROCENTESI":                     "Artrocentesi",
}


def _normalize_title(raw_title: str) -> str:
    """
    Map a raw extracted title to its canonical official name.
    Checks if any normalization key appears in the uppercased title.
    Returns the canonical name if found, otherwise returns raw_title unchanged.
    """
    upper = raw_title.upper()
    # Longer keys take priority (more specific match wins).
    # Word-boundary match — a plain substring check would let short keys like
    # "RAST" false-match inside unrelated words (e.g. "CONTRASTO").
    for key in sorted(_TITLE_NORMALIZATION, key=len, reverse=True):
        if re.search(r'\b' + re.escape(key) + r'\b', upper):
            canonical = _TITLE_NORMALIZATION[key]
            if canonical != raw_title:
                logger.info(f"Title normalized: {raw_title!r} → {canonical!r}")
            return canonical
    return raw_title


UNCLASSIFIED_TITLE = "Referto non classificato"   # no title in the report and none recognised
_UNKNOWN_TITLES = {"", "sconosciuto", UNCLASSIFIED_TITLE.lower()}

_TITLE_FILLER = {"esame", "referto", "completo", "completa", "senza", "dopo", "mezzo", "contrasto", "della",
                 "delle", "degli", "dello", "visita", "controllo", "standard", "basale"}


# A title word is also written in the report as its usual abbreviation
_TITLE_ABBREVIATIONS = {
    "elettro": r"ecg|eeg|emg|eng", "risona": r"rm|rmn", "magnet": r"rm|rmn", "tomogr": r"tc|tac",
    "comput": r"tc|tac", "radiog": r"rx", "ecocol": r"doppler|eco-?color", "ecocar": r"ecocardio|ecc",
    "ecogra": r"eco", "densit": r"moc|dexa", "minera": r"moc|dexa", "esofag": r"egds", "gastro": r"egds",
}


def _title_words_in_text(title: str, text: str) -> bool:
    """Every distinctive word of the title (by its first 6 letters, or its usual abbreviation) is in the report."""
    words = [w for w in re.findall(r"[a-zà-ÿ]+", title.lower()) if len(w) > 3 and w not in _TITLE_FILLER]
    low = text.lower()

    def present(w):
        abbr = next((a for stem, a in _TITLE_ABBREVIATIONS.items() if w.startswith(stem)), None)
        return w[:6] in low or bool(abbr and re.search(rf"\b(?:{abbr})\b", low))
    return bool(words) and all(present(w) for w in words)


# The report's own heading, used when no known title matches: a short line near the top that
# names an exam, a visit or a letter (not the hospital, ward, patient or a section label).
_HEADING_EXAM = re.compile(
    r"^(?:visita|consulenza|lettera|relazione|esame|test|valutazione|bilancio|referto d[ei]|"
    r"elettro\w+|ecocardio\w*|holter|breath test|potenziali evocati|fondo oculare|campo visivo)\b"
    r"|\b\w+(?:grafia|scopia|metria|gramma|grafica)\b", re.IGNORECASE)
_HEADING_NOT = re.compile(
    r"\b(?:ospedal\w*|aziend\w*|asl|asp|ausl|u\.\s?o\.?|unit[aà]|reparto|dipartimento|servizio|ambulatorio|"
    r"laboratorio|presidio|policlinico|clinica|casa di cura|dott\w*|prof\w*|paziente|nat[oa]|data|via|tel|"
    r"fax|pag|codice|tessera|richiest\w*|prenotazion\w*|accettazione|eseguit\w*|obiettivo|anamnesi|"
    r"conclusion\w*|diagnosi|terapia|firma|medico)\b", re.IGNORECASE)


def _heading_title(text: str) -> str | None:
    for line in [l.strip() for l in text.splitlines() if l.strip()][:40]:
        line = line.strip(" :-–—")
        words = line.split()
        if not 1 <= len(words) <= 7 or len(line) > 60 or line.endswith(".") or re.search(r"\d", line):
            continue
        if _HEADING_EXAM.search(line) and not _HEADING_NOT.search(line):
            return line[:1].upper() + line[1:].lower()
    return None


def _infer_title_with_ai(text: str) -> str | None:
    """
    Last-resort fallback: ask the LLM to identify the exam type from the report text.
    Only called when all regex/keyword approaches fail.
    Returns one of the titles from _KNOWN_EXAM_TITLES, or None.
    """
    _MODEL = os.getenv("OLLAMA_MODEL", "alibayram/medgemma")
    snippet = "\n".join(text.splitlines()[:60])
    titles_list = "\n".join(f"- {t}" for t in _KNOWN_EXAM_TITLES)

    prompt = f"""Sei un assistente medico. Leggi il seguente referto medico italiano e identifica il tipo di esame.

REFERTO (estratto):
\"\"\"
{snippet}
\"\"\"

TIPI DI ESAME DISPONIBILI:
{titles_list}

Rispondi SOLO con il nome esatto di uno dei tipi nell'elenco che meglio corrisponde al referto.
Se nessuno corrisponde, rispondi con "sconosciuto".
Non aggiungere nient'altro, solo il nome esatto."""

    try:
        response = ollama.generate(
            model=_MODEL,
            prompt=prompt,
            options={"temperature": 0, "seed": 42}
        )
        answer = response["response"].strip().strip('"').strip()
        for title in _KNOWN_EXAM_TITLES:
            if answer.lower() == title.lower():
                if not _title_words_in_text(title, text):
                    # the model picks the closest listed title even when none fits
                    # (2026-11-26: a discharge letter → "Radiografia del torace")
                    logger.warning(f"AI title {title!r} rejected: its words are not in the report")
                    return None
                logger.info(f"AI inferred exam title: {title}")
                return title
        logger.warning(f"AI title inference returned unrecognized value: {answer!r}")
        return None
    except Exception as e:
        logger.warning(f"AI title inference failed: {e}")
        return None


# Leading words that mark a line as a technique/processing note rather than
# the exam name itself (e.g. "RICOSTRUZIONE TRIDIMENSIONALE TC" describes how
# the images were reconstructed, not what was examined — the real title is
# usually on the next line, e.g. "CARDIO TC"). Kept as a short, maintainable
# list rather than trying to positively enumerate every possible exam name.
_TECHNIQUE_DESCRIPTOR_WORDS = (
    "RICOSTRUZIONE", "ELABORAZIONE", "RIELABORAZIONE", "ACQUISIZIONE",
    "PROTOCOLLO", "POST-PROCESSING", "POSTPROCESSING", "MULTIPLANARE",
)

_ADDRESS_PREFIX_RE = re.compile(
    r'^(VIA|VIALE|PIAZZA|CORSO|VICOLO|LARGO|C\.?DA|LOC\.?|STRADA)\b',
    re.IGNORECASE,
)


def _clean_title_candidate(raw_line: str) -> str:
    """Strip a trailing '[code]'/'Classe di dose'/parenthetical/department annotation."""
    cand = re.split(r'\[|\bClasse\b', raw_line.strip(), flags=re.IGNORECASE)[0].strip(' .:-=')
    cand = re.sub(r'\s*\([a-zà-ÿ][^)]*\)\s*$', '', cand).strip()  # trailing lowercase "(...)"
    cand = re.sub(r'\s+in\s+\w+$', '', cand, flags=re.IGNORECASE).strip()  # trailing " in Radiologia"
    return cand


def _title_after_anchor(text: str, anchor_re: "re.Pattern[str]", max_lines: int = 4) -> str | None:
    """
    Generic layout heuristic: some clinic export templates print the exam
    title on one of the first few lines after a fixed anchor point in the
    document (Codice Fiscale, accession number, patient age, ...) rather
    than under a distinguishing label. Trusting that structural position —
    instead of enumerating body-part vocabulary — generalizes to new clinic
    templates without new patterns; only a new anchor needs to be added by
    the caller. Skips lines that are empty or look like a technique note;
    stops (rather than guessing further into the body) once it hits either
    an address line or real content that fails the title guards.
    """
    m = anchor_re.search(text)
    if not m:
        return None
    checked = 0
    for ln in text[m.end():].splitlines():
        if not ln.strip():
            continue
        checked += 1
        if checked > max_lines:
            break
        cand = _clean_title_candidate(ln)
        if not cand:
            continue
        if any(cand.upper().startswith(w) for w in _TECHNIQUE_DESCRIPTOR_WORDS):
            continue  # technique/processing note, not the exam name — keep looking
        if _ADDRESS_PREFIX_RE.match(cand):
            break  # hit an address — this document doesn't follow the expected layout
        if 3 <= len(cand) <= 80 and re.search(r'[A-Za-zÀ-ÿ]', cand) and cand == cand.upper():
            return cand
        break  # real content that didn't pass the guards — stop rather than wander on
    return None


def extract_exam_title(text: str) -> str | None:
    """
    Extract the exam/report type from medical document text.
    Prioritizes longer, more specific exam titles.
    """
    logger.info("Extracting exam title from document")
    
    # Split text into lines for better processing
    lines = text.splitlines()
    
    # Look for specific laboratory exam patterns first (most specific)
    lab_exam_patterns = [
        r"ESAME\s+CHIMICO\s+FISICO\s+DELLE?\s+URINE?",
        r"ESAME\s+EMOCROMOCITOMETRICO",
        r"ESAME\s+BATTERIOLOGICO",
        r"ESAME\s+MICROSCOPICO",
        r"FORMULA\s+LEUCOCITARIA",
        r"CHIMICA\s+CLINICA",
        r"EMOCROMO\s+COMPLETO",
        r"PROFILO\s+LIPIDICO",
        r"FUNZIONALITÀ\s+EPATICA",
        r"FUNZIONALITÀ\s+RENALE",
        r"MARKERS?\s+TUMORALI",
        r"ORMONI\s+TIROIDEI",
        r"COAGULAZIONE"
    ]
    
    # Add radiology and imaging exam patterns (most specific first)
    radiology_exam_patterns = [
        # Ecocolordopplergrafia - cardiac FIRST (appears first in multi-exam documents)
        r"ECOCOLORDOPPLERGRAFIA\s+CARDIACA",
        # Then specific anatomical regions
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DEGLI\s+)?ARTI\s+INFERIORI\s+ARTERIOSA",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DEGLI\s+)?ARTI\s+INFERIORI\s+VENOSA",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DEGLI\s+)?ARTI\s+SUPERIORI\s+ARTERIOSA",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DEGLI\s+)?ARTI\s+SUPERIORI\s+VENOSA",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DEI\s+)?TRONCHI\s+SOVRAORTICI",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DELL')?AORTA\s+ADDOMINALE",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DELLE\s+)?ARTERIE\s+RENALI",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DEL\s+)?SISTEMA\s+VENOSO\s+PROFONDO",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DELLE\s+)?CAROTIDI",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:DELLE\s+)?ARTERIE\s+VERTEBRALI",
        r"ECOCOLORDOPPLERGRAFIA\s+(?:ARTI\s+)?(?:INFERIORI|SUPERIORI)",
        r"ECOCOLORDOPPLERGRAFIA",
        
        # Ecografia - specific regions
        r"ECOGRAFIA\s+MAMMARI[AE]\s+E\s+DELLE\s+REGIONI\s+ASCELLARI",
        r"ECOGRAFIA\s+MAMMARI[AE]\s+E\s+ASCELLARE",
        r"ECOGRAFIA\s+MAMMARI[AE]",
        r"ECOGRAFIA\s+(?:DELL')?ADDOME\s+COMPLETO",
        r"ECOGRAFIA\s+(?:DELL')?ADDOME\s+SUPERIORE",
        r"ECOGRAFIA\s+(?:DELL')?ADDOME\s+INFERIORE",
        r"ECOGRAFIA\s+(?:DELLA\s+)?PELVI\s+TRANSVAGINALE",
        r"ECOGRAFIA\s+(?:DELLA\s+)?PELVI\s+TRANSADDOMINALE",
        r"ECOGRAFIA\s+(?:DELLA\s+)?TIROIDE",
        r"ECOGRAFIA\s+(?:DEL\s+)?COLLO",
        r"ECOGRAFIA\s+(?:DELLE\s+)?MAMMELLE",
        r"ECOGRAFIA\s+(?:DEI\s+)?TESTICOLI",
        r"ECOGRAFIA\s+(?:DELLA\s+)?PROSTATA",
        r"ECOGRAFIA\s+(?:DEI\s+)?RENI\s+E\s+VESCICA",
        r"ECOGRAFIA\s+(?:DEI\s+)?RENI[\s\-]+URETERI[\s\-]+VESCICA",
        r"ECOGRAFIA\s+(?:DELL')?APP(?:ARATO)?\s+URINARIO",
        r"ECOGRAFIA\s+(?:DELLE\s+)?VIE\s+URINARIE",
        r"ECOGRAFIA\s+(?:DEL\s+)?FEGATO",
        r"ECOGRAFIA\s+(?:DELLA\s+)?COLECISTI",
        r"ECOGRAFIA\s+(?:DEL\s+)?PANCREAS",
        r"ECOGRAFIA\s+(?:DELLA\s+)?MILZA",
        r"ECOGRAFIA\s+(?:ADDOMINALE|PELVICA|TIROIDEA|EPATICA|RENALE)",
        
        # Ecocardiogramma variants
        r"ECOCARDIOGRAMMA\s+(?:COLOR\s+)?DOPPLER",
        r"ECOCARDIOGRAMMA\s+TRANSTORACICO",
        r"ECOCARDIOGRAMMA\s+TRANSESOFAGEO",
        r"ECOCARDIOGRAMMA",
        
        # Radiografia variants
        r"RADIOGRAFIA\s+(?:DEL\s+)?TORACE\s+IN\s+DUE\s+PROIEZIONI",
        r"RADIOGRAFIA\s+(?:DEL\s+)?TORACE\s+(?:IN\s+)?(?:PA|AP)",
        r"RADIOGRAFIA\s+(?:DELLA\s+)?COLONNA\s+VERTEBRALE",
        r"RADIOGRAFIA\s+(?:DEL\s+)?BACINO",
        r"RADIOGRAFIA\s+(?:DELLE\s+)?ANCHE",
        r"RADIOGRAFIA\s+(?:DEL\s+)?GINOCCHIO",
        r"RADIOGRAFIA\s+(?:DELLA\s+)?SPALLA",
        r"RADIOGRAFIA\s+(?:DEL\s+)?POLSO",
        r"RADIOGRAFIA\s+(?:DELLA\s+)?CAVIGLIA",
        r"RADIOGRAFIA\s+(?:DEL\s+)?PIEDE(?:\s+(?:SINISTRO|DESTRO|BILATERALE))?",
        r"RADIOGRAFIA\s+(?:DELL')?ADDOME",
        r"RADIOGRAFIA\s+(?:DEL\s+)?TORACE",
        
        # TAC/TC variants — "TC" prefix (no A) used in many Italian radiology reports
        r"TC\s+ADDOME\s+COMPLETO\s+(?:SENZA|CON)\s+M\.?D\.?C\.?",
        r"TC\s+TORACE\s+COMPLETO\s+(?:SENZA|CON)\s+M\.?D\.?C\.?",
        r"TC\s+(?:DELL')?ADDOME\s+(?:CON\s+)?(?:E\s+SENZA\s+)?(?:M\.?D\.?C\.?|MDC|CONTRASTO)",
        r"TC\s+(?:DEL\s+)?TORACE\s+(?:CON\s+)?(?:E\s+SENZA\s+)?(?:M\.?D\.?C\.?|MDC|CONTRASTO)",
        r"TC\s+(?:DEL\s+)?CRANIO\s+(?:CON\s+)?(?:E\s+SENZA\s+)?(?:M\.?D\.?C\.?|MDC|CONTRASTO)",
        r"TC\s+(?:DELL')?ENCEFALO\s+(?:CON\s+)?(?:E\s+SENZA\s+)?(?:M\.?D\.?C\.?|MDC|CONTRASTO)",
        r"TC\s+(?:DELLA\s+)?COLONNA\s+VERTEBRALE",
        r"TC\s+(?:DEL\s+)?RACHIDE",
        r"TC\s+(?:DEL\s+)?COLLO",
        r"TC\s+(?:ADDOME|TORACE|CRANIO|ENCEFALO|BACINO|PELVI|COLLO)\s+COMPLETO",
        r"TC\s+(?:ADDOME|TORACE|CRANIO|ENCEFALO|BACINO|PELVI|COLLO)",
        # TAC prefix variants
        r"TAC\s+(?:DELL')?ADDOME\s+(?:CON\s+)?(?:E\s+SENZA\s+)?(?:MDC|CONTRASTO)",
        r"TAC\s+(?:DEL\s+)?TORACE\s+(?:CON\s+)?(?:E\s+SENZA\s+)?(?:MDC|CONTRASTO)",
        r"TAC\s+(?:DEL\s+)?CRANIO\s+(?:CON\s+)?(?:E\s+SENZA\s+)?(?:MDC|CONTRASTO)",
        r"TAC\s+(?:DELL')?ENCEFALO\s+(?:CON\s+)?(?:E\s+SENZA\s+)?(?:MDC|CONTRASTO)",
        r"TAC\s+(?:DELLA\s+)?COLONNA\s+VERTEBRALE",
        r"TAC\s+(?:DEL\s+)?RACHIDE",
        r"TAC\s+(?:DEL\s+)?COLLO",
        r"TAC\s+(?:ADDOME|TORACE|CRANIO|ENCEFALO|COLLO)",
        # Angio-TC variants
        r"ANGIO[\s-]TC\s+(?:POLMONARE|CORONARICA|AORTICA|CEREBRALE|RENALE)?",
        r"ANGIO[\s-]TAC\s+(?:POLMONARE|CORONARICA|AORTICA|CEREBRALE|RENALE)?",
        r"CORONARO[\s-]TC",
        
        # Risonanza Magnetica variants
        r"RISONANZA\s+MAGNETICA\s+(?:DELL')?ENCEFALO",
        r"RISONANZA\s+MAGNETICA\s+(?:DELLA\s+)?COLONNA\s+VERTEBRALE",
        r"RISONANZA\s+MAGNETICA\s+(?:DEL\s+)?RACHIDE",
        r"RISONANZA\s+MAGNETICA\s+(?:DEL\s+)?MIDOLLO\s+SPINALE",
        r"RISONANZA\s+MAGNETICA\s+(?:DEL\s+)?COLLO",
        r"RISONANZA\s+MAGNETICA\s+(?:DEL\s+)?GINOCCHIO",
        r"RISONANZA\s+MAGNETICA\s+(?:DELL')?ANCA",
        r"RISONANZA\s+MAGNETICA\s+(?:DELLA\s+)?SPALLA",
        r"RISONANZA\s+MAGNETICA\s+(?:DEL\s+)?POLSO",
        r"RISONANZA\s+MAGNETICA\s+(?:DEL\s+)?GOMITO",
        r"RISONANZA\s+MAGNETICA\s+(?:DELLA\s+)?CAVIGLIA",
        r"RISONANZA\s+MAGNETICA\s+(?:DELL')?ADDOME",
        r"RISONANZA\s+MAGNETICA\s+(?:DEL\s+)?BACINO",
        r"RISONANZA\s+MAGNETICA\s+(?:DEL\s+)?FEGATO",
        r"RISONANZA\s+MAGNETICA\s+(?:DEL\s+)?SENO",
        r"RISONANZA\s+MAGNETICA\s+(?:DELLA\s+)?MAMMELLA",
        r"RISONANZA\s+MAGNETICA\s+(?:DELLA\s+)?PROSTATA",
        r"RISONANZA\s+MAGNETICA",
        
        # Other imaging modalities
        r"MAMMOGRAFIA\s+BILATERALE",
        r"MAMMOGRAFIA",
        r"DENSITOMETRIA\s+OSSEA",
        r"\bSCINTIGRAFIA\s+OSSEA",
        r"\bSCINTIGRAFIA\s+TIROIDEA",
        r"\bSCINTIGRAFIA",
        r"ANGIO\s*TAC",
        r"ANGIO\s*RM",
        
        # RX plain X-ray variants (Italian reports often use "RX" not "RADIOGRAFIA")
        r"RX\s+TORACE\s+TELECUORE(?:\s*\(\d+P\))?",
        r"RX\s+TORACE(?:\s+IN\s+DUE\s+PROIEZIONI|\s+(?:PA|AP))?",
        r"RX\s+COLONNA\s+(?:CERVICALE|DORSALE|LOMBARE|LOMBO\s*SACRALE|SACRALE)(?:\s+(?:SINISTRO|DESTRO|BILATERALE))?",
        r"RX\s+(?:BACINO|GINOCCHIO|SPALLA|ANCA|PIEDE|CAVIGLIA|POLSO|GOMITO|FEMORE|TIBIA)(?:\s+(?:SINISTRO|DESTRO|BILATERALE|SINISTRAL[EI]|DESTRAL[EI]))?",
        r"RX\s+(?:CRANIO|ADDOME|TORACE|SENI\s+PARANASALI)",

        # Exam performed listed under "Prestazioni" section (no RX/RADIOGRAFIA prefix)
        r"TORACE\s+CON\s+PROIEZIONE",
        r"TORACE\s+IN\s+(?:DUE\s+)?PROIEZIONI?",
        r"ADDOME\s+CON\s+PROIEZIONE",
        r"COLONNA\s+(?:CERVICALE|DORSALE|LOMBARE|LOMBO[-\s]SACRALE)\s+CON\s+PROIEZIONE",

        # Generic patterns (least specific, processed last)
        r"REFERTO\s+DI\s+RADIOLOGIA",
        r"REFERTO\s+RADIOLOGICO",
    ]

    # Cardiology functional tests
    cardiology_functional_patterns = [
        r"CORONAROGRAFIA",
        r"CATETERISMO\s+CARDIACO",
        r"ECOCARDIOGRAMMA\s+(?:DA\s+)?SFORZO",
        r"ECOCARDIOGRAMMA\s+(?:SOTTO\s+)?STRESS",
        r"ECOCARDIOGRAMMA\s+TRANSESOFAGEO",
        r"TEST\s+(?:DA\s+)?SFORZO\s+(?:MASSIMALE|SOTTO\s*MASSIMALE|CON\s+ECG)?",
        r"ECG\s+(?:DA\s+)?SFORZO",
        r"HOLTER\s+(?:ECG|CARDIACO)\s+(?:24|48|72)\s*(?:ORE|H)\b",
        r"HOLTER\s+PRESSORIO\s+(?:24|48)\s*(?:ORE|H)\b",
        r"HOLTER\s+(?:ECG|CARDIACO|PRESSORIO)",
        r"HOLTER\s+(?:24|48|72)\s*(?:ORE|H)\b",
        r"MONITORAGGIO\s+PRESSORIO\s+(?:24\s*ORE|AMBULATORIALE)",
        r"ELETTROCARDIOGRAMMA\s+(?:A\s+RIPOSO|DA\s+SFORZO|DINAMICO|HOLTER)",
        r"ELETTROCARDIOGRAMMA",
        r"TILT\s+(?:TEST|TABLE)",
    ]

    # Neurology / neurophysiology
    neurology_patterns = [
        r"ELETTROENCEFALOGRAMMA\s+(?:CON\s+PRIVAZIONE\s+DEL\s+SONNO|NOTTURNO|IN\s+VEGLIA\s+E\s+SONNO|DINAMICO|HOLTER)?",
        r"ELETTROENCEFALOGRAMMA",
        r"EEG\s+(?:CON\s+PRIVAZIONE\s+DEL\s+SONNO|NOTTURNO|DINAMICO|HOLTER)?",
        r"ELETTROMIOGRAFIA\s+(?:E\s+VELOCITÀ\s+DI\s+CONDUZIONE|CON\s+STUDI\s+DI\s+CONDUZIONE|DEGLI\s+ARTI\s+(?:SUPERIORI|INFERIORI))?",
        r"ELETTROMIOGRAFIA",
        r"POTENZIALI\s+EVOCATI\s+(?:VISIVI|ACUSTICI|UDITIVI|SOMATOSENSITIVI|SOMATOSENSORIALI|MOTORI)",
        r"POTENZIALI\s+EVOCATI",
        r"DOPPLER\s+TRANSCRANICO",
        r"POLISONNOGRAFIA",
        r"STUDIO\s+DEL\s+SONNO",
        r"RACHICENTESI",
        r"PUNTURA\s+LOMBARE",
        r"ESAME\s+DEL\s+LIQUIDO\s+CEREBROSPINALE",
        r"ESAME\s+(?:DEL\s+)?LIQUOR",
        r"DAT[\s-]?SCAN",
        r"DATSCAN",
        r"ELETTRONISTAGMOGRAFIA",
        r"VIDEONISTAGMOGRAFIA",
        r"ELETTRORETINOGRAMMA",
        r"ELECTRONISTAGMOGRAFIA",
    ]

    # Pulmonology / respiratory
    pulmonology_patterns = [
        r"SPIROMETRIA\s+(?:GLOBALE\s+)?(?:CON\s+TEST\s+DI\s+BRONCODILATAZIONE|CON\s+BDLT|SEMPLICE)?",
        r"SPIROMETRIA",
        r"DLCO\b",
        r"DIFFUSIONE\s+(?:DEL\s+CO|ALVEOLO[\s-]CAPILLARE)",
        r"PLETISMOGRAFIA\s+(?:CORPOREA|POLMONARE)?",
        r"PLETISMOGRAFIA",
        r"TEST\s+(?:DI|ALLA)\s+METACOLINA",
        r"TEST\s+DI\s+BRONCO\s*PROVOCAZIONE",
        r"EMOGASANALISI\s+(?:ARTERIOSA|VENOSA)?",
        r"EMOGASANALISI",
        r"PULSOSSIMETRIA\s+(?:NOTTURNA|AMBULATORIALE)?",
        r"OSSIMETRIA\s+(?:TRANSCUTANEA|NOTTURNA)?",
        r"TEST\s+DEL\s+CAMMINO\s+(?:6\s*MINUTI|6MWT)?",
    ]

    # Gastroenterology / endoscopy
    gastro_endoscopy_patterns = [
        r"ESOFAGO\s*-?\s*GASTRO\s*-?\s*DUODENO\s*SCOPIA",
        r"ESOFAGOGASTRODUODENOSCOPIA",
        r"GASTROSCOPIA",
        r"COLONO\s*SCOPIA",
        r"COLONSCOPIA\s+(?:VIRTUALE|TOTALE)?",
        r"RETTO\s*SIGMOIDO\s*SCOPIA",
        r"SIGMOIDOSCOPIA",
        r"RETTOSCOPIA",
        r"ENTEROSCOPIA\s+(?:A\s+DOPPIO\s+PALLONE|SINGOLO\s+PALLONE|PUSH)?",
        r"ENTEROSCOPIA",
        r"ECOENDOSCOPIA",
        r"ECO[\s-]ENDOSCOPIA",
        r"ENDOSONOGRAFIA",
        r"ERCP\b",
        r"COLANGIO[\s-]PANCREATOGRAFIA\s+RETROGRADA",
        r"pH[\s-]?METRIA\s+(?:ESOFAGEA|GASTRICA)?",
        r"MANOMETRIA\s+(?:ESOFAGEA|ANORETTALE)?",
        r"TEST\s+(?:DEL\s+)?RESPIRO\s+(?:ALL')?UREA",
        r"BRONCOSCOPIA\s+(?:CON\s+BAL|FIBRO)?",
        r"BRONCOSCOPIA",
        r"FIBROBRONCOSCOPIA",
        r"CAPSULA\s+(?:ENDOSCOPICA|VIDEO)",
    ]

    # Ophthalmology
    ophthalmology_patterns = [
        r"ESAME\s+(?:DEL\s+)?FONDO\s+(?:OCULARE|DELL'OCCHIO)",
        r"FUNDUS\s+OCULI",
        r"CAMPO\s+VISIVO\s+(?:COMPUTERIZZATO|AUTOMATICO|GOLDMANN)?",
        r"PERIMETRIA\s+(?:COMPUTERIZZATA|AUTOMATICA)?",
        r"TONOMETRIA\s+(?:OCULARE|AD\s+APPLANAZIONE|NON[\s-]CONTATTO)?",
        r"OCT\s+(?:(?:DELLA\s+)?MACULA|(?:DEL\s+)?NERVO\s+OTTICO|PAPILLA|RETINA)?",
        r"TOMOGRAFIA\s+A\s+COERENZA\s+OTTICA",
        r"FLUORANGIOGRAFIA\s+(?:RETINICA|OCULARE)?",
        r"ELETTRORETINOGRAMMA",
        r"PACHIMETRIA\s+(?:CORNEALE)?",
        r"TOPOGRAFIA\s+(?:CORNEALE|RETINICA)?",
    ]

    # ENT (Otorinolaringoiatria)
    ent_patterns = [
        r"AUDIOMETRIA\s+(?:TONALE\s+LIMINARE|VOCALE|IMPEDENZOMETRICA)?",
        r"AUDIOMETRIA",
        r"IMPEDENZOMETRIA\s+(?:CON\s+TEST\s+DEL\s+RIFLESSO\s+STAPEDIALE)?",
        r"IMPEDENZOMETRIA",
        r"VIDEOLARINGO\s*SCOPIA",
        r"LARINGO\s*SCOPIA\s+(?:DIRETTA|INDIRETTA|A\s+FIBRE\s+OTTICHE)?",
        r"LARINGOSCOPIA",
        r"VESTIBULOMETRIA\s+(?:ELETTRONISTAGMOGRAFICA|VIDEO)?",
        r"POSTUROGRAFIA",
        r"TEST\s+(?:CALORICO|OTONEUROLOGICO)",
        r"NASOFIBROSCOPIA",
        r"ENDOSCOPIA\s+(?:NASALE|RINOFARINGOSCOPICA)",
    ]

    # Gynecology / obstetrics
    gynecology_patterns = [
        r"PAP\s*TEST\s+(?:CERVICALE)?",
        r"PAP\s+TEST",
        r"TEST\s+HPV\s+(?:HR|HIGH[\s-]RISK)?",
        r"COLPOSCOPIA",
        r"ISTEROSCOPIA\s+(?:DIAGNOSTICA|OPERATIVA)?",
        r"ISTEROSCOPIA",
        r"ECOGRAFIA\s+OSTETRICA\s+(?:I|II|III|1°|2°|3°|PRIMO|SECONDO|TERZO)?\s*(?:TRIMESTRE)?",
        r"ECOGRAFIA\s+MORFOLOGICA",
        r"CARDIOTOCOGRAFIA",
        r"VILLOCENTESI",
        r"AMNIOCENTESI",
    ]

    # Nephrology / urology procedures
    urology_patterns = [
        r"CISTOSCOPIA",
        r"BIOPSIA\s+(?:PROSTATICA|RENALE|VESCICALE)",
        r"UROFLUSSOMETRIA",
        r"TEST\s+URODINAMICO",
        r"URODINAMICA",
    ]

    # Nuclear medicine / PET
    nuclear_patterns = [
        r"PET[\s/-]TC\s+(?:(?:TOTAL\s+BODY|TOTAL-BODY|WHOLE\s+BODY|CEREBRALE|ONCOLOGICA|CON\s+FDG)?)",
        r"PET[\s/-]TC",
        r"TOMOSCINTIGRAFIA\s+CEREBRALE",
        r"TOMOSCINTIGRAFIA",
        r"\bSCINTIGRAFIA\s+MIOCARDICA\s+(?:CON\s+STRESS|DI\s+PERFUSIONE)?",
        r"\bSCINTIGRAFIA\s+(?:OSSEA|TIROIDEA|CEREBRALE|RENALE|POLMONARE|PARATIROIDEA)",
        r"\bSCINTIGRAFIA",
        r"SPECT\s+(?:CEREBRALE|CARDIACA|OSSEA)?",
        r"SPECT",
    ]

    # Dermatology
    dermatology_patterns = [
        r"DERMATOSCOPIA\s+(?:DIGITALE|EPILUMINESCENZA|MELA-FIND)?",
        r"DERMATOSCOPIA",
        r"MICROSCOPIA\s+CONFOCALE\s+(?:CUTANEA)?",
        r"PATCH\s+TEST",
        r"PRICK\s+TEST",
        r"TEST\s+(?:ALLERGOMETRICO|ALLERGICO|INTRADERMOREAZIONE)",
        r"RAST\s+(?:PER\s+ALLERGENI)?",
    ]

    # Rheumatology / bone density
    bone_patterns = [
        r"DENSITOMETRIA\s+OSSEA\s+(?:DEXA|DXA|TOTAL\s+BODY|COL|FEMORALE)?",
        r"MOC\s+(?:DEXA|DXA|COLONNA|FEMORE)?",
        r"MINERALOMETRIA\s+OSSEA\s+COMPUTERIZZATA",
        r"CAPILLAROSCOPIA\s+(?:PERIUNGUEALE|DEL\s+LETTO\s+UNGUEALE)?",
        r"CAPILLAROSCOPIA",
    ]

    # Pathology / histology
    pathology_exam_patterns = [
        r"ESAME\s+ISTOLOGICO",
        r"ESAME\s+CITOLOGICO",
        r"ESAME\s+ANATOMO\s*PATOLOGICO",
        r"BIOPSIA\s+(?:PROSTATICA|RENALE|VESCICALE|EPATICA|LINFONODALE|CUTANEA|OSSEA)",
        r"BIOPSIA",
        r"AGOBIOPSIA\s+(?:ECO[\s-]GUIDATA|TC[\s-]GUIDATA)?",
        r"AGOBIOPSIA",
        r"REFERTO\s+(?:DI\s+)?(?:ANATOMIA\s+)?PATOLOGICA?",
        r"REFERTO\s+ISTOLOGICO",
        r"REFERTO\s+CITOLOGICO",
        r"DIAGNOSI\s+ISTOLOGICA",
        r"DIAGNOSI\s+CITOLOGICA",
        r"IMMUNOISTOCHIMICA",
        r"COLORAZIONE\s+(?:HE|H&E|EMATOSSILINA)",
        r"PREPARATO\s+ISTOLOGICO",
        r"SEZIONI\s+ISTOLOGICHE",
    ]

    # Orthopedics / rheumatology
    orthopedics_patterns = [
        r"ARTROSCOPIA\s+(?:DEL\s+)?(?:GINOCCHIO|SPALLA|ANCA|CAVIGLIA|POLSO)?",
        r"ARTROSCOPIA",
        r"ARTROGRAFIA\s+(?:DEL\s+)?(?:GINOCCHIO|SPALLA|ANCA|POLSO|GOMITO|CAVIGLIA)?",
        r"ARTROGRAFIA",
        r"ARTROCENTESI\s+(?:DEL\s+)?(?:GINOCCHIO|SPALLA|ANCA|POLSO|GOMITO|CAVIGLIA)?",
        r"ARTROCENTESI",
    ]

    # Dental / maxillofacial imaging
    dental_patterns = [
        r"ORTOPANORAMICA\s+(?:DELLE\s+)?ARCATE\s+DENTARIE",
        r"ORTOPANTOMOGRAFIA(?:\s+DIGITALE\s+DIRETTA)?",
        r"ORTOPANORAMICA",
        r"DENTALSCAN",
        r"TC\s+(?:DENTALE|DENTOSCAN|ARCATE\s+DENTARIE)",
    ]

    # Combine all pattern groups
    all_specific_patterns = (
        lab_exam_patterns
        + radiology_exam_patterns
        + pathology_exam_patterns
        + cardiology_functional_patterns
        + neurology_patterns
        + pulmonology_patterns
        + gastro_endoscopy_patterns
        + ophthalmology_patterns
        + ent_patterns
        + gynecology_patterns
        + urology_patterns
        + nuclear_patterns
        + dermatology_patterns
        + bone_patterns
        + orthopedics_patterns
        + dental_patterns
    )

    # ── HELPER: detect lines that are service/modality listings (not exam titles) ──────
    # Centres list their offered services in the header, one per line OR bullet-separated.
    # We never want to pick a match from those lines.
    def _is_service_line(ln: str) -> bool:
        """Return True if the line looks like a centre-capability listing, not an exam title."""
        stripped = ln.strip()
        # Bullet-separated: "TAC • ECOGRAFIA • RM"
        if "•" in stripped or "·" in stripped:
            return True
        # Dash-separated list: "Radiologia - Ecografia - TAC"
        parts = re.split(r'\s+-\s+', stripped)
        if (len(parts) >= 3
                and all(re.match(r'^[A-Za-zÀ-ÿ\s\.]+$', p.strip()) for p in parts if p.strip())):
            return True
        # Single short word (1-2 words, no article/preposition) in early header area
        # — these are individual service-list items like "Ecografia", "Senologia"
        words = stripped.split()
        # Allow short exact canonical titles (ECG, MOC…) but flag generic single-word
        # modality names that should not win over specific multi-word titles
        ambiguous_singles = {
            # Single-word modality/department names
            "ECOGRAFIA", "RADIOLOGIA", "SENOLOGIA", "DENTALSCAN",
            "MAMMOGRAFIA", "ORTOPANTOMOGRAFIA", "TC", "TAC", "RM",
            "TOMOGRAFIA", "SCINTIGRAFIA", "PET", "SPECT",
            "FISIOTERAPIA", "LOGOPEDIA", "NEUROLOGIA", "CARDIOLOGIA",
            "ORTOPEDIA", "DERMATOLOGIA", "OCULISTICA", "AUDIOLOGIA",
            "ODONTOIATRIA", "PSICOLOGIA", "DIETOLOGIA", "ANDROLOGIA",
            # Two-word generic modality names (technique only, no body part)
            "RISONANZA MAGNETICA",
            "TOMOGRAFIA COMPUTERIZZATA",
            "VISITE SPECIALISTICHE",
            "RADIOLOGIA DIGITALE",
            "ECOCOLOR DOPPLER",
            "MEDICINA NUCLEARE",
        }
        # Imaging-centre letterheads commonly list their equipment/services with a
        # generic marketing/technique qualifier tacked on, e.g. "Ortopantomografia
        # digitale diretta", "Risonanza Magnetica ad alto campo 1,5 Tesla", "TC 3D
        # multislices 16 strati" — one such line per service. Strip these known
        # qualifier tails before judging service-list membership, so the line still
        # reduces to a bare entry already in ambiguous_singles, regardless of word
        # count (these qualifiers describe the *centre's* capability, never what
        # was actually done for this specific patient).
        _qualifier_stripped = re.sub(
            r'\s+(?:DIGITALE\s+DIRETTA|PEDIATRICA|AD\s+ALTO\s+CAMPO(?:\s+[\d,.]+\s*TESLA)?|'
            r'3D\s+MULTISLICES?\s+\d+\s+STRATI?)\s*$',
            '', stripped.upper()
        ).strip()
        if _qualifier_stripped in ambiguous_singles:
            return True
        if (len(words) <= 2
                and all(re.match(r'^[A-Za-zÀ-ÿ]+$', w) for w in words)
                and not any(c.isdigit() for c in stripped)
                and stripped.upper() in ambiguous_singles):
            return True
        return False

    # ── HELPER: find the line index where the report body prose begins ────────────────
    _body_re = re.compile(
        r"^(L['''](?:esame|indagine|esplorazione|indagato)|"
        r"Si\s+(?:osserva|rileva|evidenzia|apprezza|nota)|"
        r"Esame\s+(?:eseguito|effettuato|ecografico|radiologico)|"
        r"Indagine\s+(?:eseguita|effettuata|radiologica|ecografica)|"
        r"Il\s+(?:paziente|tracciato|presente|reperto)|"
        r"La\s+(?:paziente|struttura|funzione|sonda|cute)|"
        r"In\s+(?:sede|regione|corrispondenza)|"
        r"Non\s+si\s+(?:rilevano|apprezzano|evidenziano)|"
        r"Alla\s+(?:valutazione|esplorazione)|"
        r"Lo\s+studio|"
        r"(?:Dalla|Alla)\s+(?:visita|indagine))",
        re.IGNORECASE,
    )

    def _find_body_start(lns: list[str]) -> int:
        """Return index of first line that looks like report body prose."""
        for i, ln in enumerate(lns):
            s = ln.strip()
            if _body_re.match(s) and len(s) > 20:
                return i
        # Fallback: first line > 60 chars that is majority-lowercase (prose, not heading).
        # A ratio check (not just an absolute lowercase count) matters here: an ALL-CAPS
        # title line with a trailing annotation like "- Classe di dose:II" can rack up
        # more than a handful of lowercase letters from that annotation alone, which
        # would otherwise misfire as "body" and cut the title line out of the search zone.
        for i, ln in enumerate(lns):
            s = ln.strip()
            lower_count = sum(1 for c in s if c.islower())
            upper_count = sum(1 for c in s if c.isupper())
            if len(s) > 60 and lower_count > 10 and lower_count > upper_count:
                return i
        return len(lns)  # body not found

    # ── HELPER: check if title is anatomically compatible with body text ──────────────
    def _title_compatible(title: str, body: str) -> bool:
        """
        Return False only when there is a CLEAR mismatch between what the title says
        and what the body is about.  Returns True when uncertain (avoids false negatives).
        Short bodies (< 80 chars) don't have enough context — always return True.
        """
        if len(body.strip()) < 80:
            return True  # not enough body to judge
        t = title.upper()
        b = body.upper()
        # (title_keywords, required_body_keywords)
        # A check fires only when title contains at least one title_key AND
        # the body contains NONE of the body_keys — that's the mismatch case.
        checks = [
            (["MAMMARI", "ASCELL"],          ["MAMMELL", "MAMMARI", "GHIANDOLAR", "CISTI", "LINFONOD", "SONDA", "ECOGRAF", "ESAME"]),
            (["ADDOME COMPLETO", "ADDOME SUP", "ADDOME INF"], ["FEGATO", "MILZA", "RENE", "PANCREAS", "COLECISTI", "ADDOMINALE", "PARENCHIM"]),
            (["TORACE"],                     ["POLMON", "PLEUR", "COSTE", "CAMPO", "PROIEZI", "RX", "RADIOGRAFI"]),
            (["TIROIDE", "TIROIDEA"],        ["TIROIDE", "LOBO", "NODULO", "ISTMO"]),
            (["TRONCHI SOVRAORTICI"],        ["CAROTIDE", "VERTEBRALE", "INTIMA", "IMT", "FLUSSO"]),
            (["ARTI INFERIORI"],             ["FEMORAL", "POPLITE", "TIBIALE", "SAFENA", "ARTO"]),
            (["PROSTATA"],                   ["PROSTATA", "ZONA PERIFERICA", "VOLUME"]),
        ]
        for title_keys, body_keys in checks:
            if any(k in t for k in title_keys):
                return any(k in b for k in body_keys)
        return True  # no specific check matched → assume compatible

    # ── HELPER: collect pattern matches from a text segment, returning (pos, raw) ─────
    def _collect(segment: str) -> list[tuple[int, str]]:
        hits: list[tuple[int, str]] = []
        for pat in all_specific_patterns:
            for m in re.finditer(pat, segment, re.IGNORECASE):
                raw = m.group(0).strip()
                ls = segment.rfind('\n', 0, m.start()) + 1
                le = segment.find('\n', m.end())
                if le == -1:
                    le = len(segment)
                if _is_service_line(segment[ls:le]):
                    continue
                hits.append((m.start(), raw))
        return hits

    def _best_from_hits(hits: list[tuple[int, str]], prefer_last: bool = False) -> str | None:
        """Deduplicate by canonical title and pick best."""
        if not hits:
            return None
        canon_pos: dict[str, int] = {}
        for pos, raw in hits:
            c = _normalize_title(raw)
            if prefer_last:
                # Keep LATEST occurrence (closest to body)
                canon_pos[c] = max(canon_pos.get(c, -1), pos)
            else:
                # Keep EARLIEST occurrence (primary exam)
                canon_pos[c] = min(canon_pos.get(c, pos), pos)
        if prefer_last:
            return max(canon_pos.keys(), key=lambda c: (canon_pos[c], len(c)))
        return min(canon_pos.keys(), key=lambda c: (canon_pos[c], -len(c)))

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE A — Locate the body start line
    # ══════════════════════════════════════════════════════════════════════════════
    body_line_idx = _find_body_start(lines)
    # If body covers most of the document (≤ 5 non-blank lines before it), there
    # is no meaningful header/title zone — fall through to Phase D directly.
    non_blank_before = sum(1 for ln in lines[:body_line_idx] if ln.strip())
    # Body must be found early enough that there is a meaningful title zone:
    # at least 3 non-blank lines before the body AND the body is not at the very end.
    body_found = non_blank_before >= 3 and body_line_idx < len(lines) - 1
    body_text = "\n".join(lines[body_line_idx: body_line_idx + 30])
    logger.debug(f"Body detected at line {body_line_idx}/{len(lines)}, non_blank_before={non_blank_before}")

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE B — Search the "title zone": lines immediately before the body
    #
    # The real exam title is almost always written on a line just above the body
    # prose.  By limiting the search window we exclude services-list items that
    # appear much earlier in the header.
    # Strategy: prefer the LAST match in the zone (= closest to body start).
    # ══════════════════════════════════════════════════════════════════════════════
    TITLE_ZONE_LINES = 30
    zone_start_idx = max(0, body_line_idx - TITLE_ZONE_LINES)
    zone_text = "\n".join(lines[zone_start_idx:body_line_idx])

    zone_hits = _collect(zone_text) if body_found else []
    zone_title = _best_from_hits(zone_hits, prefer_last=True) if zone_hits else None

    if zone_title:
        # ── PHASE C: body validation ─────────────────────────────────────────
        if _title_compatible(zone_title, body_text):
            logger.info(f"Exam title from title zone: {zone_title!r}")
            return zone_title
        else:
            logger.warning(
                f"Title-zone title {zone_title!r} not compatible with body; "
                "inferring from body text"
            )
            ai_result = _infer_title_with_ai(body_text or text)
            if ai_result:
                return ai_result
            return zone_title  # better than nothing

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE D — Full-document fallback (documents without standard structure)
    # Strategy: EARLIEST match wins (primary exam listed first)
    # Also apply body validation and AI fallback.
    # ══════════════════════════════════════════════════════════════════════════════
    full_hits = _collect(text)
    full_title = _best_from_hits(full_hits, prefer_last=False)

    if full_title:
        if _title_compatible(full_title, body_text):
            logger.info(f"Exam title from full-doc search: {full_title!r}")
            return full_title
        else:
            logger.warning(
                f"Full-doc title {full_title!r} not compatible with body; "
                "inferring from body text"
            )
            ai_result = _infer_title_with_ai(body_text or text)
            if ai_result:
                return ai_result
            return full_title

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE D2 (additive) — structured "Prestazioni" / "Prestazione" layout
    # Hospital export layouts (e.g. IOS SPA) print the exam after a header line:
    #     Prestazioni
    #     TAC ORECCHIO [10314] Classe dose: undefined
    # Capture the exam name on the same line or the next non-empty line, stripping
    # any trailing "[code]" or "Classe dose" annotations. Runs only after the
    # regex phases above found nothing, so existing extractions are unaffected.
    # ══════════════════════════════════════════════════════════════════════════════
    _prest_m = re.search(r'Prestazion[ei]\s*:?\s*(.*?)(?:\[|\bClasse\b|\n|$)', text, re.IGNORECASE)
    if _prest_m:
        _cand = _prest_m.group(1).strip(' .:-=')
        if not _cand:
            for _ln in text[_prest_m.end():].splitlines():
                if _ln.strip():
                    _cand = re.split(r'\[|\bClasse\b', _ln.strip(), flags=re.IGNORECASE)[0].strip(' .:-=')
                    break
        if _cand and 3 <= len(_cand) <= 60 and re.search(r'[A-Za-zÀ-ÿ]', _cand):
            _prest_title = _normalize_title(_cand)
            logger.info(f"Exam title from 'Prestazioni' layout: {_prest_title!r}")
            return _prest_title

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE D3 (additive) — structured "Esami Refertati" layout
    # Another export layout (e.g. Ce.d.i.to. S.r.l. — Centro Diagnostico Padovano)
    # prints the exam under its own header line:
    #     Esami Refertati :
    #     RM CERVICALE SENZA M.D.C.
    # Same extraction logic as the "Prestazioni" phase above, just keyed on a
    # different label. Runs only after all earlier phases found nothing.
    # ══════════════════════════════════════════════════════════════════════════════
    _esref_m = re.search(r'Esami\s+Refertati\s*:?\s*(.*?)(?:\[|\bClasse\b|\n|$)', text, re.IGNORECASE)
    if _esref_m:
        _cand = _esref_m.group(1).strip(' .:-=')
        if not _cand:
            for _ln in text[_esref_m.end():].splitlines():
                if _ln.strip():
                    _cand = re.split(r'\[|\bClasse\b', _ln.strip(), flags=re.IGNORECASE)[0].strip(' .:-=')
                    break
        if _cand and 3 <= len(_cand) <= 60 and re.search(r'[A-Za-zÀ-ÿ]', _cand):
            _esref_title = _normalize_title(_cand)
            logger.info(f"Exam title from 'Esami Refertati' layout: {_esref_title!r}")
            return _esref_title

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE D3b (additive) — structured "Esami Effettuati" layout
    # Another export layout prints the exam right on the label line itself,
    # in sentence case, with no repeated ALL-CAPS line to fall back on:
    #     Referto
    #     Paziente: Tedesco Alfredo   Nato Il: 23/02/2001   Data: 12/10/2023
    #     Esami Effettuati:   TC Massiccio Facciale
    #     Esame eseguito senza M.D.C. ev
    # Same extraction logic as "Prestazioni"/"Esami Refertati" above, just
    # keyed on this label. Runs only after all earlier phases found nothing.
    # ══════════════════════════════════════════════════════════════════════════════
    _esaeff_m = re.search(r'Esami\s+Effettuati\s*:?\s*(.*?)(?:\[|\bClasse\b|\n|$)', text, re.IGNORECASE)
    if _esaeff_m:
        _cand = _esaeff_m.group(1).strip(' .:-=')
        if not _cand:
            for _ln in text[_esaeff_m.end():].splitlines():
                if _ln.strip():
                    _cand = re.split(r'\[|\bClasse\b', _ln.strip(), flags=re.IGNORECASE)[0].strip(' .:-=')
                    break
        if _cand and 3 <= len(_cand) <= 60 and re.search(r'[A-Za-zÀ-ÿ]', _cand):
            _esaeff_title = _normalize_title(_cand)
            logger.info(f"Exam title from 'Esami Effettuati' layout: {_esaeff_title!r}")
            return _esaeff_title

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASES D4-D6 (additive) — generic "anchor, then title" layouts
    #
    # A growing set of clinic export templates print the exam title a fixed
    # structural distance from some OTHER anchor on the page — not under a
    # distinguishing label — and the anchor varies by clinic:
    #     C.F.: RSSMRA80A01H501U           |  Num. Acc.: 649                | anni 46
    #     RM CRANIO                        |  RX RACHIDE ... CLASSE DI DOSE |  MANO SINISTRA=Classe di dose: I
    # Rather than enumerating body-part vocabulary per clinic (unbounded —
    # e.g. "avambraccio", "ghiandole salivari" aren't in any pattern list),
    # _title_after_anchor() trusts the document's own layout: scan the first
    # few lines after the anchor, skip ones that are empty or look like a
    # technique/processing note rather than the exam name itself (e.g.
    # "RICOSTRUZIONE TRIDIMENSIONALE TC"), and accept the first remaining
    # candidate that looks like a real title (short, all-caps, not an
    # address). This generalizes to new clinic templates without new code —
    # only a new anchor regex needs to be added below. Runs only after every
    # earlier phase (including AI) found nothing.
    # ══════════════════════════════════════════════════════════════════════════════
    _anchors = [
        CF_RE,
        re.compile(r'(?:Num\.?\s*Acc\.?|Accettazione)\s*N?\.?\s*:?\s*[0-9/.]+', re.IGNORECASE),
        re.compile(r'\banni\s+\d{1,3}\b', re.IGNORECASE),
    ]
    for _anchor_re in _anchors:
        _anchor_title = _title_after_anchor(text, _anchor_re)
        if _anchor_title:
            _anchor_title = _normalize_title(_anchor_title)
            logger.info(f"Exam title from anchor layout ({_anchor_re.pattern[:30]}...): {_anchor_title!r}")
            return _anchor_title

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE D7 (additive) — generic modality-prefix line fallback
    #
    # Some clinic layouts print the exam title as a bare, unlabeled line in the
    # title zone with no other structural anchor nearby (no CF / Num.Acc. / anni):
    #     SANT'ANASTASIA 01/02/2024
    #     ECOGRAFIA CUTE E TESSUTO SOTTOCUTANEO
    #     Formazione cistica sottocutanea corpuscolata di circa 17 mm ...
    # The specific-pattern lists above enumerate "modality + body region" but can
    # never cover every region ("cute e tessuto sottocutaneo", "scheletro
    # costale", "gamba", "total body", ...) — that's an unbounded vocabulary.
    # Instead, trust the layout the same way _title_after_anchor() does: scan
    # the title zone closest-to-body-first for a line that simply *starts* with
    # a recognized modality keyword and otherwise looks like a title — ALL
    # CAPS, sentence case ("Ecografia del bacino per screening lussazione
    # dell'anca"), or even all-lowercase ("rx diretta articolazione
    # temporomandibolare...", seen in at least one clinic layout) — reasonable
    # length, not a service listing. Case is deliberately not checked: the
    # title-zone restriction plus the anchored modality-prefix match already
    # do the real filtering. Runs only after every specific pattern and every
    # anchor above found nothing.
    # ══════════════════════════════════════════════════════════════════════════════
    _MODALITY_PREFIX_RE = re.compile(
        r'^(?:ECOCOLORDOPPLERGRAFIA|ECOCOLORDOPPLER|ECOGRAFIA|ECOTOMOGRAFIA|ECD|ECO|'
        r'RADIOGRAFIA|RX|CARDIO\s*TC|TC|TAC|ANGIO[\s-]?TC|ANGIO[\s-]?TAC|CORONARO[\s-]?TC|'
        r'RISONANZA\s+MAGNETICA|RM|ANGIO[\s-]?RM|'
        r'MAMMOGRAFIA|DENSITOMETRIA(?:\s+OSSEA)?|MOC|SCINTIGRAFIA|PET(?:[\s-]?TC)?|'
        r'STUDIO\s+(?:DEL|DELL[A\'])\b)',
        re.IGNORECASE,
    )
    _search_lines = lines[zone_start_idx:body_line_idx] if body_found else lines
    for _ln in reversed(_search_lines):
        if not _ln.strip():
            continue
        _cand = _clean_title_candidate(_ln)
        if not _cand or _is_service_line(_ln):
            continue
        if any(_cand.upper().startswith(w) for w in _TECHNIQUE_DESCRIPTOR_WORDS):
            continue
        if (_MODALITY_PREFIX_RE.match(_cand) and 3 <= len(_cand) <= 80
                and re.search(r'[A-Za-zÀ-ÿ]', _cand)):
            _modality_title = _normalize_title(_cand)
            logger.info(f"Exam title from generic modality-prefix line: {_modality_title!r}")
            return _modality_title

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE D8 (additive) — "ID PAZIENTE:" anchor with known visit/exam vocabulary
    #
    # Centro Medico Cardiologico PALMA prints cardiology consultation notes and
    # functional exams under a fixed "ID PAZIENTE:" anchor, but — unlike every
    # other layout above — the line that follows is written in sentence case,
    # not ALL CAPS ("Visita cardiologica", "Ecografia cardiaca"), so it fails
    # the ALL-CAPS guard used everywhere else. It is also frequently run
    # together with the following prose with no line break in the extracted
    # text ("Visita cardiologicaRitmo sinusale..."). Rather than loosening the
    # ALL-CAPS guard generally (which would start accepting body prose as
    # titles elsewhere), match the small, closed set of visit/exam phrases
    # this one clinic actually uses — verified directly against its own
    # corpus — so only these exact real phrases are ever extracted, never
    # invented ones.
    # ══════════════════════════════════════════════════════════════════════════════
    _idpaz_m = re.search(r'ID\s*PAZIENTE\s*:\s*', text, re.IGNORECASE)
    if _idpaz_m:
        _after = text[_idpaz_m.end():].lstrip()[:200]
        _visit_patterns = [
            r"Visita\s+successiva\s+alla\s+prima",
            r"Visita\s+cardiologica",
            r"Monitoraggio\s+continuo\s*(?:\(\s*24\s*h\s*\))?\s*della\s+pressione\s+arteriosa",
            r"Ecodopplergrafia\s+cardiaca",
            r"Ecografia\s+cardiaca",
            r"Elettrocardiogram+a",
            r"Eco\s*colordoppler\s+arterioso\s+arti\s+(?:superiori|inferiori)",
            r"ECOCOLORDOPPLER\s+(?:dei\s+)?T\.?\s*S\.?\s*A\.?",
        ]
        for _vp in _visit_patterns:
            _vm = re.search(_vp, _after, re.IGNORECASE)
            if _vm:
                _visit_title = _normalize_title(_vm.group(0).strip())
                logger.info(f"Exam title from 'ID PAZIENTE' visit vocabulary: {_visit_title!r}")
                return _visit_title

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE D9 (additive) — generic outpatient-visit-note structural fallback
    #
    # Some consultation notes genuinely have no exam/visit-type label printed
    # anywhere in the document — not a missed pattern, verified by searching
    # the full text — yet still have real clinical content laid out in the
    # standard Italian outpatient-visit structure:
    #     Anamnesi: ...
    #     Esame obiettivo: ...
    #     ECG ...
    #     Diagnosi: ...
    #     Terapia: ...
    # This is a clinic-agnostic structural signature, not tied to any one
    # clinic's letterhead or vocabulary, so it generalizes to future clinics
    # using the same note format. Only fires when every phase above —
    # including the specific-pattern lists, every anchor, and the generic
    # modality-prefix scan — found nothing, and only labels what the
    # structure itself demonstrates: that an ECG was performed (an explicit,
    # content-based signal) implies a cardiology visit; otherwise the note is
    # labeled with the generic (real, standard) Italian term for a specialist
    # consultation rather than guessing a specialty that isn't evidenced.
    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE D8b (2026-11-26) — the report's own heading line ("Visita dermatologica", "Lettera di dimissione")
    heading = _heading_title(text)
    if heading:
        logger.info(f"Exam title from the report heading: {heading!r}")
        return heading

    if re.search(r'\bAnamnesi\s*:', text, re.IGNORECASE) and re.search(r'\bEsame\s+obiettivo\s*:', text, re.IGNORECASE):
        if re.search(r'\bECG\b', text, re.IGNORECASE):
            logger.info("Exam title from visit-note structure (ECG present): 'Visita cardiologica'")
            return "Visita cardiologica"
        logger.info("Exam title from visit-note structure (generic): 'Visita specialistica'")
        return "Visita specialistica"

    # ══════════════════════════════════════════════════════════════════════════════
    # PHASE E — AI inference on full text (last resort)
    # ══════════════════════════════════════════════════════════════════════════════
    logger.warning("No specific exam title found — trying AI inference")
    ai_title = _infer_title_with_ai(text)
    if ai_title:
        return ai_title

    logger.warning("No specific exam title found")
    return None

def extract_metadata(file_bytes: bytes, text: str | None = None) -> dict:
    logger.info("Extracting metadata from PDF")

    # cmdoc: `text` lets DOCX/TXT/CDA/image documents use the same extraction; for a PDF it is None
    # and everything below runs exactly as in LexiCare.
    if text is None:
        text, doc = extract_text_from_pdf(file_bytes)
    else:
        doc = None
    
    logger.info(f"Successfully extracted {len(text)} chars from document")
    logger.info("Searching for patient information in document")
    # Pattern più robusti per i dati anagrafici italiani
    name_patterns = [
        # Use non-greedy matching and better boundaries for formal titles
        r"Sig\.?\s+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"Sig\.ra\s+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"Signor[ae]?\s+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"Dott\.?\s+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"Dr\.?\s+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"Dr\.ssa\s+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"Prof\.?\s+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        # Standard field patterns with boundaries
        r"(?:Paziente|Nome)[\s:.-]+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"(?:Cognome)[\s:.-]+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"(?:Nome e cognome|Nominativo)[\s:.-]+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"(?:Assistito|Soggetto)[\s:.-]+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        r"(?:Destinatario|Per|Richiedente)[\s:.-]+([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$|D\.|C\.F\.|\d)",
        # Pattern for reports with name on next line
        r"Nome[\s:.-]*\n\s*([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$)",
        r"Paziente[\s:.-]*\n\s*([A-ZÀ-ÿ]+(?:\s+[A-ZÀ-ÿ]+)?)\s*(?:\n|$)"
    ]

    # Patterns for date of birth - enhanced for Italian medical documents
    birth_date_patterns = [
        # Labeled patterns (most specific first)
        r"(?:D\.?\s*Nasc\.?|Data di nascita|Nato il|Nata il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:DN|d\.n\.|D\.N\.)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Nascita|Birth|Born)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Data nasc\.?|D\.nasc\.?)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Nato\/a il|Nato\/a in data)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Luogo e data di nascita).*?([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Nato a).*?(?:il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Nata a).*?(?:il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Data nascita|D\.nascita)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:D\.?\s*Nasc\.?|Data di nascita)[\s:.-]*\n\s*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # Age-context: "anni N DD/MM/YYYY" — date after anni (e.g. ilovepdf OCR layout)
        r"anni\s+\d+\s+([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # Age-context: "DD/MM/YYYY\nanni N" — date on line immediately before anni (direct-text column layout)
        r"([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})\s*\n\s*anni\s+\d+",
        # "Paziente: Name (DD/MM/YYYY)" — birth date in parentheses on the patient header line
        r"(?:Paziente|Nome|Patient)[^\n(]+\(([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})\)",
    ]
    
    # Patterns for exam/report dates - comprehensive Italian medical formats
    date_patterns = [
        # Standard Italian exam date patterns
        r"(?:Data|Data esame|Data referto|Data del referto)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # Italian specific medical date patterns
        r"(?:Refertato il|Refertazione)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Eseguito il|Effettuato il|Eseguito in data)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:In data|Il giorno|Nella giornata del)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Del|dell'|della)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # Healthcare service patterns
        r"(?:Prestazione del|Prestazione effettuata il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Visitato il|Visita del|Visita effettuata il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Controllo del|Controllo effettuato il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # Appointment and procedure patterns
        r"(?:Appuntamento del|Appuntamento in data)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Prelievo del|Prelievo effettuato il|Campionamento)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Analisi del|Analisi effettuate il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # Administrative patterns
        r"(?:Accettazione|Accettato il|Ricevuto il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Registrato il|Protocollato il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        r"(?:Emesso il|Stampato il|Rilasciato il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # Time and date patterns
        r"(?:Data e ora|Data e orario)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # Patterns where date appears on next line
        r"(?:Data|Data esame|Refertato il)[\s:.-]*\n\s*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # Italian formal date signature: "Comune li, DD/MM/YYYY" or "Comune, lì DD/MM/YYYY"
        r"[A-Za-zÀ-ÿ]+\s+l[iì][,\s]+([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        # "CITY DD/MM/YYYY" — city name then date directly (no "li," keyword)
        r"[A-ZÀ-ÿ'][A-Za-zÀ-ÿ']+\s+([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
    ]
    
    # Cerca nome paziente con i vari pattern
    patient_name = None
    _extracted_birthdate_from_name_line: str | None = None  # shared with birth_date section

    # --- Pass 0: "NAME BIRTHDATE" on the same line (unlabeled, IOS-style reports) ---
    # Layout: "MALAMISURA ANTONIO 09/04/1945" directly above "REFERTO N." or CF line.
    # Also catches private-clinic layouts that put "Cognome Nome  gg/mm/aaaa" as a header.
    _name_birthdate_re = re.compile(
        r'^([A-ZÀ-ÿ][A-ZÀ-ÿ\'-]+(?:\s+[A-ZÀ-ÿ][A-ZÀ-ÿ\'-]+)+?)'   # all-caps name (2+ words)
        r'\s+(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})\s*$',                  # birthdate at end of line
        re.MULTILINE
    )
    _p0_match = _name_birthdate_re.search(text)
    if _p0_match:
        _raw_p0_name = _p0_match.group(1).strip()
        _raw_p0_date = _p0_match.group(2).strip()
        # Validate: name must not contain admin words
        _p0_words = _raw_p0_name.split()
        _p0_admin = {
            'data', 'centro', 'medico', 'via', 'tel', 'dott', 'sede', 'operativa',
            'legale', 'radiologia', 'ecografia', 'risonanza', 'laboratorio', 'patologia',
            'clinica', 'uoc', 'asl', 'ospedale', 'medicina', 'reparto', 'azienda',
            'pomigliano', 'napoli', 'roma', 'milano',  # common city names
        }
        if (2 <= len(_p0_words) <= 5
                and not any(w.lower() in _p0_admin for w in _p0_words)):
            patient_name = _raw_p0_name.title()
            _extracted_birthdate_from_name_line = _raw_p0_date
            logger.info(f"Found patient name+birthdate (Pass 0, unlabeled line): {patient_name}, {_raw_p0_date}")

    # --- Pass 1: labeled patterns (Sig., Nome:, Paziente:, etc.) ---
    labeled_name_patterns = [
        # "Nome: Rossi Mario"
        r"Nome:\s+([A-ZÀ-ÿ][a-zà-ÿ]+(?:\s+[A-ZÀ-ÿ][a-zà-ÿ]+)+?)(?:\s*\n|$|Età|Age)",
        # "Paziente: / Nome: / Patient:"
        # one-line header "Paziente: Rossi Mario   Nato Il: 14/03/1959   Data: …": the next field ends the name
        r"(?:Nome|Paziente|Patient)[\s:.-]+([A-ZÀ-ÿ][a-zà-ÿ]+(?:\s+[A-ZÀ-ÿ][a-zà-ÿ]+)+?)(?:\s*\n|$|Età|Age|D\.|C\.F\.|\d|\s*\(|\s+(?:Nat[oa](?:/a)?|Data|Sesso|Et[àa]|Cod(?:ice)?)\b)",
        # "Sig. / Sig.ra Mario Rossi"
        r"Sig\.?r?a?\.?\s+([A-ZÀ-ÿ][A-Za-zà-ÿ]+(?:\s+[A-ZÀ-ÿ][A-Za-zà-ÿ]+)+?)(?:\s*\n|$|D\.|C\.F\.|\d|Età)",
        # "Intestato a: / Per:"  — require colon so bare "per" in body prose doesn't match
        r"(?m)^(?:Intestato a|Per:)\s+([A-ZÀ-ÿ][A-Za-zà-ÿ]+(?:\s+[A-ZÀ-ÿ][A-Za-zà-ÿ]+)+?)(?:\s*\n|$|D\.|C\.F\.|\d)",
        # explicit "Paziente:" label
        r"(?m)^Paziente[\s:.-]+([A-ZÀ-ÿ][A-Za-zà-ÿ]+(?:\s+[A-ZÀ-ÿ][A-Za-zà-ÿ]+)+?)(?:\s*\n|$|D\.|C\.F\.|\d|\s*\(|\s+(?:Nat[oa](?:/a)?|Data|Sesso|Et[àa]|Cod(?:ice)?)\b)",
    ]

    admin_words = {
        'data', 'centro', 'medico', 'via', 'tel', 'dott', 'sede', 'operativa',
        'legale', 'fisioterapia', 'logopedia', 'visite', 'specialistiche',
        'radiologia', 'ecografia', 'risonanza', 'magnetica', 'laboratorio',
        # Medical institution / department terms
        'patologia', 'clinica', 'uoc', 'asl', 'ospedale', 'pronto', 'soccorso',
        'medicina', 'urgenza', 'reparto', 'divisione', 'unita', 'direttore',
        'direttrice', 'responsabile', 'azienda', 'sanitaria', 'regione',
    }

    for pattern in labeled_name_patterns:
        name_match = re.search(pattern, text, re.I | re.MULTILINE)
        if name_match:
            raw_name = name_match.group(1).strip()
            cleaned_name = re.sub(r'\s+', ' ', raw_name).title()
            if (3 <= len(cleaned_name) <= 50
                    and not re.search(r'\d', cleaned_name)
                    and not re.search(r'[^\w\sÀ-ÿ\'-]', cleaned_name)
                    and not any(w.lower() in admin_words for w in cleaned_name.split())):
                patient_name = cleaned_name
                logger.info(f"Found patient name via labeled pattern: {patient_name}")
                break
            else:
                logger.debug(f"Labeled pattern hit but failed validation: {cleaned_name}")

    # --- Pass 2: metadata-anchor fallback ---
    # OCR often reads columns independently, so "Sig." may appear far from the actual
    # patient name in the extracted text.  The most reliable anchor is the CF *value*
    # itself (16-char alphanumeric code) — in both column layouts the patient name
    # appears on the line(s) immediately before the CF value.
    # If no CF value is found we fall back to anchoring on label keywords.
    if not patient_name:
        text_lines = text.splitlines()
        skip_re = re.compile(
            r'\d{5}|@|\.it\b|www\.|•|·|^\d'
            r'|\b(Via|Viale|Corso|Piazza|Sede|Operativa|Legale|Tel|Fax|Dott|Dr\.?)\b',
            re.I
        )
        name_re = re.compile(
            r'^[A-ZÀ-ÿ][A-Za-zà-ÿ\'-]+(?:\s+[A-ZÀ-ÿ][A-Za-zà-ÿ\'-]+)+$'
        )

        def _scan_back_for_name(lines, anchor_idx, window=5):
            for ln in reversed(lines[max(0, anchor_idx - window):anchor_idx]):
                ls = ln.strip()
                if not ls or skip_re.search(ls):
                    continue
                if (name_re.match(ls)
                        and not any(w.lower() in admin_words for w in ls.split())):
                    return ls.title()
            return None

        # 2a: Anchor on the actual CF value line — appears right after patient name
        cf_anchor_idx = None
        for i, ln in enumerate(text_lines):
            m = CF_RE.search(ln.strip())
            if m:
                cf_val = re.sub(r'\s+', '', m.group(1).upper())
                if len(cf_val) == 16:
                    cf_anchor_idx = i
                    break

        if cf_anchor_idx is not None:
            patient_name = _scan_back_for_name(text_lines, cf_anchor_idx, window=4)
            if patient_name:
                logger.info(f"Found patient name via CF-value anchor: {patient_name}")

        # 2b: Fallback — anchor on label keywords (works when CF value not found)
        if not patient_name:
            label_anchor_re = re.compile(
                r"C\.F\.[:.\s]|Codice Fiscale|Data di nascita|Data nasc\.?|D\.?\s*Nasc",
                re.I
            )
            label_anchor_idx = next(
                (i for i, ln in enumerate(text_lines) if label_anchor_re.search(ln)), None
            )
            if label_anchor_idx is not None:
                # Check if the name is embedded IN the anchor line before the label keyword
                # (happens when PyMuPDF merges "Di Marzo Elisabetta" + "data di nascita:" into one line)
                _anchor_line = text_lines[label_anchor_idx]
                _lm = label_anchor_re.search(_anchor_line)
                if _lm and _lm.start() > 0:
                    _before = _anchor_line[:_lm.start()].strip()
                    # Extract leading proper-name words; the last word may have a label
                    # suffix merged into it (e.g. "Elisabetta" + "data" → "Elisabettadata")
                    _name_word_re = re.compile(r'^[A-ZÀ-ÿ][A-Za-zà-ÿ\'-]{1,11}$')
                    _merge_sfx = ('data', 'nato', 'nata', 'nascita', 'cfcodice')
                    _cw = []
                    for _w in _before.split():
                        if _name_word_re.match(_w):
                            _cw.append(_w)
                        else:
                            # Try stripping a known merge suffix from the word
                            _wl = _w.lower()
                            for _sfx in _merge_sfx:
                                if _wl.endswith(_sfx) and len(_w) > len(_sfx) + 2:
                                    _prefix = _w[:len(_w) - len(_sfx)]
                                    if _name_word_re.match(_prefix):
                                        _cw.append(_prefix)
                                    break
                            break  # stop adding words after a non-name token
                    if len(_cw) >= 2:
                        _cand = ' '.join(_cw)
                        if not any(_wrd.lower() in admin_words for _wrd in _cw):
                            patient_name = _cand.title()
                            logger.info(f"Found patient name embedded in anchor line: {patient_name}")
                if not patient_name:
                    patient_name = _scan_back_for_name(text_lines, label_anchor_idx, window=10)
                    if patient_name:
                        logger.info(f"Found patient name via label anchor: {patient_name}")

        # --- Pass 3: closest-to-exam-body ---
        # For private-clinic reports with no CF and no Sig./Nome: label, the patient
        # demographics line ("Cod.(N) Name anni N birthdate") sits right above the exam
        # title.  Find the first all-caps exam title line and extract the name from the
        # line(s) immediately preceding it using age/date as context clues.
        if not patient_name:
            exam_kws = [
                'ECOGRAFIA', 'RADIOGRAFIA', 'RX ', 'RISONANZA MAGNETICA', 'MAMMOGRAFIA',
                'TC ADDOME', 'TC TORACE', 'TC CRANIO', 'TAC', 'ECOCARDIOGRAMMA',
                'ECOCOLORDOPPLERGRAFIA', 'ESAME CHIMICO', 'ESAME EMOCROMOCITOMETRICO',
                'SCINTIGRAFIA', 'DENSITOMETRIA', 'ANGIO', 'EEG', 'ECG',
            ]
            exam_title_idx = next(
                (i for i, ln in enumerate(text_lines)
                 if ln.strip() and len(ln.strip()) > 10
                 and not ln.strip().startswith('---')  # exclude "--- PAGINA N ---" separators
                 and (ln.strip().isupper()
                      or any(ln.strip().startswith(kw) for kw in exam_kws))),
                None
            )
            if exam_title_idx is not None:
                # Pattern: name followed immediately by age or date
                name_with_context = re.compile(
                    r'([A-ZÀ-ÿ][A-Za-zà-ÿ]+(?:\s+[A-ZÀ-ÿ][A-Za-zà-ÿ]+)+)'
                    r'\s+(?:anni\s+\d+|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})',
                    re.I
                )
                # "Cod.(N) Firstname Lastname" — patient-code prefix before name
                cod_re = re.compile(
                    r'Cod\.\([^)]+\)\s+([A-ZÀ-ÿ][A-Za-zà-ÿ]+(?:\s+[A-ZÀ-ÿ][A-Za-zà-ÿ]+)+)',
                    re.I
                )
                for ln in reversed(text_lines[max(0, exam_title_idx - 5):exam_title_idx]):
                    ls = ln.strip()
                    if not ls:
                        continue
                    # Try name + age/date context first (handles "Cod.(N) Name anni N")
                    m = name_with_context.search(ls)
                    if m:
                        candidate = m.group(1).strip()
                        if (3 <= len(candidate) <= 50
                                and not any(w.lower() in admin_words for w in candidate.split())):
                            patient_name = candidate.title()
                            logger.info(f"Found patient name closest to body: {patient_name}")
                            break
                    # "Cod.(N) Name" — code prefix before name, age/date on next line
                    mc = cod_re.search(ls)
                    if mc:
                        candidate = mc.group(1).strip()
                        if (3 <= len(candidate) <= 50
                                and not any(w.lower() in admin_words for w in candidate.split())):
                            patient_name = candidate.title()
                            logger.info(f"Found patient name via Cod. prefix: {patient_name}")
                            break
                    # Bare name match fallback (whole line is just the name)
                    if name_re.match(ls) and not skip_re.search(ls):
                        if not any(w.lower() in admin_words for w in ls.split()):
                            patient_name = ls.title()
                            logger.info(f"Found patient name (bare) closest to body: {patient_name}")
                            break

    # --- Pass 4 (additive): export-header caret line ----------------------------
    # Many private-clinic PDFs begin with an export/index header of the form
    #   "366.023Zucaro Margherita107.004^"  or  "203326Esposito Giovanni Battista24165^"
    # i.e.  <digits[.digits]> <Name (Title Case)> <digits[.digits]> ^
    # The patient name sits between the leading and trailing numeric blocks.
    # This runs ONLY as a last resort when all earlier passes failed, so it does
    # not affect any report already handled by the existing patterns above.
    if not patient_name:
        _caret_re = re.compile(
            r'^[\d.]+\s*'
            r'([A-ZÀ-Ÿ][A-Za-zà-ÿ\']+(?:\s+[A-ZÀ-Ÿ][A-Za-zà-ÿ\']+)+?)'
            r'\s*[\d.]+\s*\^',
            re.MULTILINE,
        )
        _cm = _caret_re.search(text)
        if _cm:
            _cand = re.sub(r'\s+', ' ', _cm.group(1)).strip().title()
            if (3 <= len(_cand) <= 50
                    and not re.search(r'\d', _cand)
                    and not any(w.lower() in admin_words for w in _cand.split())):
                patient_name = _cand
                logger.info(f"Found patient name via caret export-header: {patient_name}")

    # Cerca data di nascita
    birth_date = None

    # Pass 0 may have already captured the birth date from the "NAME BIRTHDATE" line.
    if _extracted_birthdate_from_name_line:
        _raw = _extracted_birthdate_from_name_line
        try:
            normalized = re.sub(r'[.-]', '/', _raw)
            parts = normalized.split('/')
            if len(parts) == 3:
                day, month, year = parts
                if len(year) == 2:
                    year = ("19" if int(year) > 30 else "20") + year
                if _plausible_date(day, month, year, 1900):
                    birth_date = f"{int(day):02d}/{int(month):02d}/{year}"
                    logger.info(f"Birth date from Pass 0 name line: {birth_date}")
        except (ValueError, TypeError):
            pass

    if not birth_date:
        for pattern in birth_date_patterns:
            birth_match = re.search(pattern, text, re.I)
            if birth_match:
                try:
                    raw_birth_date = birth_match.group(1)
                    # Normalizza formato data a DD/MM/YYYY
                    normalized_birth_date = re.sub(r'[.-]', '/', raw_birth_date)
                    
                    # Parse and validate the date components
                    parts = normalized_birth_date.split('/')
                    if len(parts) == 3:
                        day, month, year = parts
                        
                        # Convert year to 4 digits if necessary
                        if len(year) == 2:
                            year_int = int(year)
                            if year_int > 50:  # Born before 1950 -> 19xx
                                year = "19" + year
                            else:  # Born after 1950 -> 20xx  
                                year = "20" + year
                        
                        # Validate date ranges
                        day_int, month_int, year_int = int(day), int(month), int(year)
                        if _plausible_date(day_int, month_int, year_int, 1900):   # born 1900..today
                            
                            birth_date = f"{day:0>2}/{month:0>2}/{year}"
                            logger.info(f"Found birth date with pattern: {pattern} -> {birth_date}")
                            break
                        else:
                            logger.warning(f"Birth date out of valid range: {normalized_birth_date}")
                            continue
                    else:
                        logger.warning(f"Invalid birth date format: {raw_birth_date}")
                        continue
                        
                except (IndexError, ValueError) as e:
                    logger.warning(f"Error processing birth date: {str(e)}")
                    continue
    
    # CF-anchor fallback for birth date: in OCR column layouts the "D.Nasc." label and
    # its value are extracted far apart. The birth date always appears on the line
    # immediately after the CF value, so anchor on the CF value and look one line ahead.
    if not birth_date:
        _bd_lines = text.splitlines()
        for _i, _ln in enumerate(_bd_lines):
            _m = CF_RE.search(_ln.strip())
            if _m:
                _cf_val = re.sub(r'\s+', '', _m.group(1).upper())
                if len(_cf_val) == 16:
                    for _next in _bd_lines[_i + 1: _i + 4]:
                        _dm = re.search(r'([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})', _next.strip())
                        if _dm:
                            try:
                                _raw = re.sub(r'[.-]', '/', _dm.group(1))
                                _p = _raw.split('/')
                                if len(_p) == 3:
                                    _d, _mo, _y = int(_p[0]), int(_p[1]), _p[2]
                                    if len(_p[2]) == 2:
                                        _y = ('19' if int(_p[2]) > 50 else '20') + _p[2]
                                    if _plausible_date(_d, _mo, _y, 1900):
                                        birth_date = f"{_d:02d}/{_mo:02d}/{_y}"
                                        logger.info(f"Found birth date via CF anchor: {birth_date}")
                            except (ValueError, IndexError):
                                pass
                            break
                break

    # Cerca data esame/referto con i vari pattern
    report_date = None
    for pattern in date_patterns:
        date_match = re.search(pattern, text, re.I)
        if date_match:
            try:
                # Safely extract the first capturing group
                raw_report_date = date_match.group(1)
                # Normalizza formato data a DD/MM/YYYY
                normalized_report_date = re.sub(r'[.-]', '/', raw_report_date)
                
                # Parse and validate the date components
                parts = normalized_report_date.split('/')
                if len(parts) == 3:
                    day, month, year = parts
                    
                    # Convert year to 4 digits if necessary
                    if len(year) == 2:
                        year_int = int(year)
                        if year_int > 50:  # Likely 19xx
                            year = "19" + year
                        else:  # Likely 20xx
                            year = "20" + year
                    
                    # Validate date ranges
                    day_int, month_int, year_int = int(day), int(month), int(year)
                    if _plausible_date(day_int, month_int, year_int, 1980):   # examined 1980..today

                        candidate_date = f"{day:0>2}/{month:0>2}/{year}"
                        # Skip this date if it matches the already-found birth date
                        if candidate_date == birth_date:
                            logger.debug(f"Skipping date {candidate_date} — matches birth date")
                            continue
                        report_date = candidate_date
                        logger.info(f"Found exam date with pattern: {pattern} -> {report_date}")
                        break
                    else:
                        logger.warning(f"Exam date out of valid range: {normalized_report_date}")
                        continue
                else:
                    logger.warning(f"Invalid exam date format: {raw_report_date}")
                    continue
                    
            except (IndexError, ValueError) as e:
                logger.warning(f"Pattern {pattern} matched but error processing date: {str(e)}")
                continue
            
    # If the per-pattern loop exhausted all patterns without finding a non-birth date,
    # scan ALL 4-digit-year dates in document order and take the first one ≠ birth_date.
    if not report_date:
        for m in re.finditer(r'([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{4})', text, re.I):
            try:
                raw = m.group(1)
                norm = re.sub(r'[.-]', '/', raw)
                parts = norm.split('/')
                if len(parts) != 3:
                    continue
                d, mo, y = parts
                d_i, mo_i, y_i = int(d), int(mo), int(y)
                if not _plausible_date(d_i, mo_i, y_i, 1980):
                    continue
                cand = f"{d_i:02d}/{mo_i:02d}/{y}"
                if cand != birth_date:
                    report_date = cand
                    logger.info(f"Found exam date via full-scan fallback: {cand}")
                    break
            except (ValueError, IndexError):
                continue

    # Recupera codice fiscale
    try:
        codice_fiscale = find_cf(text, doc)
        logger.info(f"Found CF: {codice_fiscale or 'Not found'}")
    except Exception as e:
        logger.error(f"Error finding CF: {str(e)}")
        codice_fiscale = None
    
    # Get report title and classify report type
    try:
        report_title = extract_exam_title(text) or UNCLASSIFIED_TITLE
        category_hint = _category_from_title(report_title)
        report_category = classify_report_type(text, report_title, category_hint=category_hint)
        logger.info(f"Report classification: {report_category} (title: {report_title})")
    except Exception as e:
        logger.error(f"Error extracting/classifying report type: {str(e)}")
        report_title = UNCLASSIFIED_TITLE
        report_category = "radiology"  # Default fallback (degrades gracefully, unlike laboratory)
    
    # Extract laboratory values — only for laboratory reports.
    # The lab-value patterns are tuned for "test name + numeric value" rows and
    # false-positive on narrative prose in radiology/pathology reports (e.g.
    # "anni 44", "misurano 5 mm" get misread as test=value pairs).
    if report_category == "laboratory":
        try:
            lab_values = extract_laboratory_values(text)
            logger.info(f"Extracted {len(lab_values)} laboratory parameters")
        except Exception as e:
            logger.error(f"Error extracting laboratory values: {str(e)}")
            lab_values = {}
    else:
        lab_values = {}

    # Extract qualitative text findings (sediment, etc.)
    try:
        text_findings = extract_text_findings(text)
        logger.info(f"Extracted text findings: {list(text_findings.keys())}")
    except Exception as e:
        logger.error(f"Error extracting text findings: {str(e)}")
        text_findings = {}
    
    # Extract all date types
    try:
        extracted_dates = extract_exam_dates(text)
        # Use extracted dates if available, fallback to existing logic
        if 'report_date' in extracted_dates:
            report_date = extracted_dates['report_date']
        elif 'exam_date' in extracted_dates:
            report_date = extracted_dates['exam_date']
        elif 'acceptance_date' in extracted_dates:
            report_date = extracted_dates['acceptance_date']
        # Keep the existing report_date if no new dates found
    except Exception as e:
        logger.error(f"Error extracting dates: {str(e)}")
        extracted_dates = {}

    # Age-based birth year estimation — fallback when no explicit birth date is found.
    # Formula: age at report date = report_year - birth_year  OR  report_year - birth_year - 1
    #   depending on whether the birthday has already passed in the report year.
    # Since we don't know the birthday, both are valid:
    #   y_low  = report_year - age - 1  (birthday not yet passed)
    #   y_high = report_year - age      (birthday already passed)
    # We store the range "y_low/y_high" (e.g. "1979/1980").
    birth_year_estimated = None
    if not birth_date:
        _age_m = re.search(r'\banni\s+(\d{1,3})\b', text, re.I)
        if _age_m:
            _age = int(_age_m.group(1))
            import datetime as _dt
            _ref_year = None
            if report_date:
                try:
                    _ref_year = int(report_date.split('/')[-1])
                except (ValueError, IndexError):
                    pass
            if not _ref_year:
                _ref_year = _dt.datetime.now().year
            if 0 < _age < 120:
                _y_low  = _ref_year - _age - 1   # birthday not yet passed in report year
                _y_high = _ref_year - _age        # birthday already passed in report year
                birth_year_estimated = f"{_y_low}/{_y_high}"
                logger.info(f"Birth year range from age {_age} at report year {_ref_year}: {birth_year_estimated}")

    # Additive fallback: some clinics print the age as "Età: NN" / "Eta' NN"
    # instead of "anni NN". Only runs when no birth date and the "anni" form above
    # did not already produce an estimate.
    if not birth_date and not birth_year_estimated:
        _eta_m = re.search(r"Et[àa]'?\s*[:.]?\s*(\d{1,3})\b", text, re.I)
        if _eta_m:
            _age = int(_eta_m.group(1))
            import datetime as _dt
            _ref_year = None
            if report_date:
                try:
                    _ref_year = int(report_date.split('/')[-1])
                except (ValueError, IndexError):
                    pass
            if not _ref_year:
                _ref_year = _dt.datetime.now().year
            if 0 < _age < 120:
                _y_low  = _ref_year - _age - 1
                _y_high = _ref_year - _age
                birth_year_estimated = f"{_y_low}/{_y_high}"
                logger.info(f"Birth year range from 'Età' {_age} at report year {_ref_year}: {birth_year_estimated}")

    return {
        "full_text"          : text,
        "patient_name"       : patient_name,
        "birth_date"         : birth_date,
        "birth_year_estimated": birth_year_estimated,
        "codice_fiscale"     : codice_fiscale,
        "report_date"        : report_date,
        "report_type"        : report_title,
        "report_category"    : report_category,
        "laboratory_values"  : lab_values,
        "text_findings"      : text_findings,
        "extracted_dates"    : extracted_dates,
    }

def extract_laboratory_values(text: str) -> dict:
    """
    Extract laboratory test values, units, and reference ranges from Italian medical reports.
    Handles both single-line and multi-line formats.
    """
    logger.info("Extracting laboratory values from text")

    lab_values = {}
    lines = text.split('\n')
    
    # Known test names for exact matching
    known_tests = [
        # Urinalysis
        'Colore', 'Aspetto', 'Limpidezza', 'Ph', 'PH', 'Glucosio', 'Proteine', 
        'Emoglobina', 'Corpi Chetonici', 'Bilirubina', 'Urobilinogeno', 
        'Peso Specifico', 'Densità', 'Nitriti', 'Esterasi Leucocitaria',
        
        # Hematology
        'WBC', 'RBC', 'HGB', 'HCT', 'MCV', 'MCH', 'MCHC', 'RDW', 'PLT', 'MPV',
        'NEU', 'LYN', 'MON', 'EOS', 'BAS',
        
        # Chemistry
        'GLUCOSIO', 'CREATININA', 'UREA', 'SODIO', 'POTASSIO', 'CALCIO', 'ALBUMINA',
        'BILIRUBINA TOTALE', 'GOT/AST', 'GPT/ALT', 'CPK', 'INR', 'PTT',
        'PROTEINA C REATTIVA', 'AMILASI PANCREATICA', 'COLINESTERASI',
        'ATTIVITA\' PROTROMBINICA'
    ]
    
    # Exclude patterns - lines that are definitely not lab values
    exclude_patterns = [
        r'\b(A\.S\.L\.|OSPEDALE|PATOLOGIA|CLINICA|DIRETTORE|VIALE|NAPOLI|TEL\.|EMAIL)\b',
        r'(lab\.ospmare@libero\.it|081-18775094|Metamorfosi)',
        r'(Cod\.|Sig\.|Provenienza|C\.F\.|Nosologico|D\.Nasc\.)',
        r'(Accettato il|Refertato il|ESAME|RISULTATO|UNITA)',
        r'(IL T\.S\.L\.B\.|IL SANITARIO RESPONSABILE|Pag\.)',
        r'(ESAME CHIMICO FISICO|ESAME EMOCROMOCITOMETRICO|FORMULA LEUCOCITARIA)',
        r'(fine referto|\.\.\.|§S§)',
        r'^\s*[0-9]+/mm3\s*$',  # Unit-only lines
        r'RIFERIMENTO\s*$',  # Reference header
        # Add administrative and non-medical data exclusions
        r'\b(Data:|Nome:|Età:|ID PAZIENTE|Centro Medico|per la Diagnosi|Direttore)\b',
        r'\b(Via\s+\w+|Tel\.|www\.|\.it)\b',
        r'\b(Ecocolordopplergrafia|L\'esame eseguito|ha evidenziato)\b',
        r'\b(Circolo venoso|profondo|superficiale)\b',
        r'^\s*\d{1,2}:\s*\d{1,2}\s*$',  # Time patterns
        r'^\s*\d{1,2}/\d{1,2}/\d{4}\s*$',  # Date patterns
        r'^\s*\d+\s*$'  # Pure numbers without context
    ]
    
    # Process lines sequentially for multi-line format
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        
        # Skip empty or excluded lines
        if (len(line) < 2 or 
            any(re.search(pattern, line, re.IGNORECASE) for pattern in exclude_patterns)):
            i += 1
            continue
        
        # Check if current line is a test name
        test_name = None
        for known_test in known_tests:
            if line.upper() == known_test.upper() or line.strip() == known_test:
                test_name = line.strip()            # as written in the report
                break
        
        # Also check for test names that start the line (inline row format)
        inline_parsed = None
        if not test_name:
            for known_test in known_tests:
                if (line.upper().startswith(known_test.upper() + ' ') or
                        line.upper().startswith(known_test.upper() + '\t')):
                    test_name = line[:len(known_test)].strip()   # as written in the report
                    remaining = line[len(known_test):].strip()
                    if remaining:
                        inline_parsed = _parse_inline_row(remaining)
                    break

        if test_name:
            if inline_parsed is not None:
                # Inline format: all row data on one line — use it directly, don't read next lines
                value = inline_parsed['value']
                unit = inline_parsed['unit']
                reference = inline_parsed['reference']
                abnormal = inline_parsed['abnormal']
                if not abnormal and reference:
                    abnormal = compare_value_to_reference(value, reference)
                lab_values[test_name] = {
                    'value': value,
                    'unit': unit,
                    'reference': reference,
                    'abnormal': abnormal,
                    'type': 'inline',
                    'category': determine_test_category(test_name),
                    'line_number': i + 1,
                }
                logger.debug(f"Extracted inline lab value: {test_name} = {value}")
            else:
                # Column/multiline format: value is on the lines below the test name
                value = None
                unit = None
                reference = None
                abnormal = False

                for offset in range(1, min(5, len(lines) - i)):
                    next_line = lines[i + offset].strip()

                    if not next_line:
                        continue

                    # Stop if we hit another test name
                    if any(next_line.upper() == test.upper() for test in known_tests):
                        break

                    if value is None:
                        numeric_match = re.search(r'([0-9]+[.,]?[0-9]*)\s*(\*?)', next_line)
                        if numeric_match:
                            value = numeric_match.group(1)
                            if numeric_match.group(2) == '*':
                                abnormal = True
                        elif any(qual in next_line.upper() for qual in [
                            'ASSENTE', 'ASSENTI', 'NEGATIVO', 'POSITIVO', 'GIALLO', 'PAGLIERINO',
                            'VELATO', 'LIMPIDO', 'TORBIDO'
                        ]):
                            value = next_line
                            abnormal = '*' in next_line

                    elif not unit and len(next_line) < 15 and any(u in next_line for u in [
                        'mg/dl', 'g/dl', 'EU/dl', 'Leu/ul', 'mm3', '/mm3', '%', 'ng/ml', 'mU/ml'
                    ]):
                        unit = next_line

                    # a range has numbers ('0 - 10'): a dash alone is not one — the sediment note after the
                    # last row ('Tappeto di Emazie - Rari Leucociti -') is a result, not this row's reference
                    elif not reference and (('-' in next_line and re.search(r'\d', next_line))
                                            or next_line.upper() in ['ASSENTE', 'ASSENTI']):
                        reference = next_line

                if value:
                    if not abnormal and reference:
                        abnormal = compare_value_to_reference(value, reference)
                    lab_values[test_name] = {
                        'value': value,
                        'unit': unit or '',
                        'reference': reference or '',
                        'abnormal': abnormal,
                        'type': 'multiline',
                        'category': determine_test_category(test_name),
                        'line_number': i + 1,
                    }
                    logger.debug(f"Extracted multiline lab value: {test_name} = {value}")
        
        i += 1

    # --- COLUMN-FORMAT PASS ---
    # OCR of multi-column PDFs often extracts all test names first (column 1),
    # then all values (column 2) many lines later. The multiline lookahead above
    # can't bridge that gap. If we found fewer than 1/3 of expected tests, try
    # positional column mapping.
    if len(lab_values) < max(1, len(known_tests) // 3):
        col_result = _extract_column_format(lines, known_tests, exclude_patterns)
        for k, v in col_result.items():
            if k not in lab_values:
                lab_values[k] = v

    # Also try single-line patterns for blood chemistry
    single_line_patterns = [
        # Italian format: Proteine: 15 * mg/dl (0 - 10)
        r'^([A-Za-z\s]+):\s+([0-9]+[.,]?[0-9]*|\w+)\s*(\*?)\s*([a-zA-Z%/]+)?\s*(?:\(([^)]+)\))?',
        
        # Common hematology format: TEST VALUE UNIT
        r'^(WBC|RBC|HGB|HCT|MCV|MCH|MCHC|RDW|PLT|MPV|NEU|LYN|MON|EOS|BAS)\s+([0-9]+[.,]?[0-9]*)\s*(\*?)\s*([^\s]+)?',
        
        # Chemistry with reference ranges: TEST VALUE UNIT REFERENCE  
        r'^([A-Z][A-Za-z\s/]{2,25}?)\s+([0-9]+[.,]?[0-9]*)\s*(\*?)\s*([a-zA-Z%/]+)?\s+([0-9]+[.,]?[0-9]*\s*[-–]\s*[0-9]+[.,]?[0-9]*|[<>≤≥]=?\s*[0-9]+[.,]?[0-9]*)',
        
        # Simple test value format
        r'^([A-Z]{3,})\s+([0-9]+[.,]?[0-9]*)\s*(\*?)'
    ]
    
    taken_lines = {v.get('line_number') for v in lab_values.values()}
    taken_names = {k.upper() for k in lab_values}
    for line_num, line in enumerate(lines):
        line = line.strip()
        if line_num + 1 in taken_lines:
            continue

        # Skip if already processed or invalid
        if (len(line) < 5 or 
            any(re.search(pattern, line, re.IGNORECASE) for pattern in exclude_patterns)):
            continue
        
        for pattern in single_line_patterns:
            match = re.search(pattern, line, re.IGNORECASE)
            if match:
                groups = match.groups()
                test_name = groups[0].strip()
                value = groups[1].strip()
                abnormal_flag = groups[2] if len(groups) > 2 else ""
                unit = groups[3] if len(groups) > 3 and groups[3] else ""
                reference = _normalize_reference(groups[4]) if len(groups) > 4 and groups[4] else ""
                
                # For Italian format with colon, clean up test name
                if ':' in test_name:
                    test_name = test_name.replace(':', '').strip()
                
                # Skip if already extracted (any spelling) or invalid name
                if (test_name.upper() in taken_names or 
                    len(test_name) < 2 or 
                    test_name.isdigit()):
                    continue
                
                # Skip administrative/demographic fields that aren't lab tests
                admin_fields = [
                    'DATA', 'NOME', 'ETA', 'PAZIENTE', 'CODICE', 'ID',
                    'VIA', 'TEL', 'TELEFONO', 'EMAIL', 'CENTRO', 'AMBULATORIO',
                    'MEDICO', 'DOTTORE', 'SPECIALISTA', 'OSPEDALE', 'CLINICA',
                    'REPARTO', 'SERVIZIO', 'DIAGNOSI', 'CONCLUSIONI'
                ]
                
                if test_name.upper() in admin_fields:
                    continue
                # A header field ("Data di nascita", "Nato il", "Data referto", "Sesso") or a "value"
                # that is really the start of a date ("14" in "14/03/1959") is not a lab value.
                if re.match(r'(?i)^(data|nat[oa]|luogo|sesso|et[aà]|cod(ice)?)\b', test_name):
                    continue
                if re.match(r'\s*[/.-]\d', line[match.end(2):]):
                    continue
                
                # For non-numeric values, ensure they look like medical test results
                if not re.match(r'^[0-9]+[.,]?[0-9]*$', value):
                    # Allow specific qualitative medical values
                    valid_qualitative = [
                        'ASSENTE', 'ASSENTI', 'NEGATIVO', 'POSITIVO', 'GIALLO', 'PAGLIERINO',
                        'VELATO', 'LIMPIDO', 'TORBIDO', 'PRESENTE', 'PRESENTI', 'NORMALE',
                        'ALTERATO', 'ALTO', 'BASSO'
                    ]
                    if not any(qual in value.upper() for qual in valid_qualitative):
                        continue
                
                abnormal = '*' in abnormal_flag or '*' in line
                # Programmatic comparison fallback
                if not abnormal and reference:
                    abnormal = compare_value_to_reference(value, reference)

                lab_values[test_name] = {
                    'value': value,
                    'unit': unit,
                    'reference': reference,
                    'abnormal': abnormal,
                    'type': 'single_line',
                    'category': determine_test_category(test_name),
                    'line_number': line_num + 1
                }
                taken_names.add(test_name.upper())
                logger.debug(f"Extracted single-line lab value: {test_name} = {value}")
                break
    
    logger.info(f"Extracted {len(lab_values)} laboratory values")
    return lab_values

def determine_test_category(test_name: str) -> str:
    """Determine the category of a laboratory test based on its name."""
    test_upper = test_name.upper()
    
    # Hematology/Blood count tests
    if any(term in test_upper for term in [
        'WBC', 'RBC', 'HGB', 'HCT', 'PLT', 'NEU', 'LYN', 'MON', 'EOS', 'BAS',
        'MCV', 'MCH', 'MCHC', 'RDW', 'MPV',
        'NEUTROFILI', 'LINFOCITI', 'MONOCITI', 'EOSINOFILI', 'BASOFILI',
        'GLOBULI', 'EMOGLOBINA', 'EMATOCRITO', 'PIASTRINE', 'LEUCOCIT',
        'FORMULA LEUCOCITARIA', 'EMOCROMOCITOMETRICO'
    ]):
        return 'hematology'
    
    # Coagulation tests
    elif any(term in test_upper for term in [
        'PROTROMBINICA', 'INR', 'PTT', 'RATIO', 'FIBRINOGENO', 'COAGULAZIONE'
    ]):
        return 'coagulation'
    
    # Urinalysis tests
    elif any(term in test_upper for term in [
        'COLORE', 'ASPETTO', 'PH', 'PESO SPECIFICO', 'LIMPIDEZZA', 'DENSITA',
        'PROTEINE URINE', 'GLUCOSIO URINE', 'SANGUE URINE', 'LEUCOCITI URINE',
        'NITRITI', 'ESTERASI', 'CILINDRI', 'ERITROCITI URINE', 'BATTERI URINE',
        'CELLULE EPITELIALI', 'CORPI CHETONICI', 'UROBILINOGENO', 'SEDIMENTO'
    ]) or (any(term in test_upper for term in ['PROTEINE', 'EMOGLOBINA', 'GLUCOSIO']) and 
           'URINE' in test_upper.replace('_', ' ')):
        return 'urinalysis'
    
    # Chemistry/Biochemistry tests (default for most blood tests)
    else:
        return 'chemistry'

def extract_exam_dates(text: str) -> dict:
    """
    Extract various dates from Italian medical reports.
    Returns a dictionary with different types of dates found.
    """
    dates = {}
    
    # Enhanced date patterns for Italian medical reports
    date_patterns = {
        'exam_date': [
            r"(?:Data esame|Data del esame)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
            r"(?:Eseguito il|Effettuato il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
            r"(?:Prelievo|Prelievo del|Prelievo effettuato il)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})"
        ],
        'report_date': [
            r"(?:Refertato il|Refertazione)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
            r"(?:Data referto|Data del referto)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
            # Italian formal signature line: "Città li, DD/MM/YYYY"
            r"[A-Za-zÀ-ÿ]+\s+l[iì][,\s]+([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
        ],
        'acceptance_date': [
            r"(?:Accettato il|Accettazione)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})",
            r"(?:Ricevuto il|Data accettazione)[\s:.-]*([0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{2,4})"
        ]
    }
    
    for date_type, patterns in date_patterns.items():
        for pattern in patterns:
            match = re.search(pattern, text, re.I)
            if match:
                date_str = match.group(1)
                # Normalize date format
                normalized_date = re.sub(r'[.-]', '/', date_str)
                dates[date_type] = normalized_date
                logger.info(f"Found {date_type}: {normalized_date}")
                break  # Use first match for each date type
    
    return dates

def _category_from_title(title: str | None) -> str | None:
    """
    Infer report category directly from the already-extracted exam title,
    instead of re-deriving it from keyword counts on the noisy full document
    text. The title is short and clean (e.g. "RM Lombosacrale Senza M.D.C.",
    "Test Da Sforzo", "Esame Emocromocitometrico"), so a small set of markers
    is enough — no need to duplicate the full body-part pattern lists used
    for extraction. Returns None when the title gives no reliable signal
    (e.g. "sconosciuto", or a title that didn't come from a named exam
    pattern), in which case the caller falls back to keyword-based scoring.
    """
    if not title or title.strip().lower() in _UNKNOWN_TITLES:
        return None
    t = title.upper()

    pathology_markers = [
        "ISTOLOGIC", "CITOLOGIC", "ANATOMO PATOLOGIC", "BIOPSIA", "AGOBIOPSIA",
    ]
    if any(m in t for m in pathology_markers):
        return "pathology"

    laboratory_markers = [
        "ESAME EMOCROMOCITOMETRICO", "ESAME CHIMICO", "CHIMICA CLINICA",
        "COAGULAZIONE", "FORMULA LEUCOCITARIA", "SIEROLOGIA",
        "MARCATORI TUMORALI", "ESAME DELLE URINE", "ESAME URINE",
        # single-panel reports (2026-11-25: "GLICEMIA", "ELETTROLITI" … fell to radiology)
        "EMOCROMO", "GLICEMIA", "EMOGLOBINA GLICATA", "FUNZIONALITA RENALE", "FUNZIONALITÀ RENALE",
        "FUNZIONALITA EPATICA", "FUNZIONALITÀ EPATICA", "FUNZIONALITA TIROIDEA", "FUNZIONALITÀ TIROIDEA",
        "ORMONI TIROIDEI", "ELETTROLITI", "ASSETTO LIPIDICO", "PROFILO LIPIDICO", "ASSETTO MARZIALE",
        "MARCATORI CARDIACI", "PROTEINA C REATTIVA", "EMOGASANALISI", "MICROALBUMINURIA", "AMILASI",
        "LIPASI", "VITAMINA D", "VITAMINA B12", "ANALISI DEL SANGUE", "ESAMI EMATOCHIMICI",
    ]
    if any(m in t for m in laboratory_markers) or re.search(r"\b(?:VES|TSH|PSA|INR|HBA1C)\b", t):
        return "laboratory"

    radiology_markers = [
        "RADIOGRAFIA", "ECOGRAFIA", "ECOCOLORDOPPLERGRAFIA", "ECOCARDIOGRAMMA",
        "ELETTROCARDIOGRAMMA", "MAMMOGRAFIA", "DENSITOMETRIA", "MOC",
        "MINERALOMETRIA", "SCINTIGRAFIA", "TOMOSCINTIGRAFIA", "PET", "SPECT",
        "RISONANZA MAGNETICA", "ORTOPANORAMICA", "ORTOPANTOMOGRAFIA",
        "DENTALSCAN", "ARTROSCOPIA", "ARTROGRAFIA", "ARTROCENTESI",
        "CAPILLAROSCOPIA", "TEST DA SFORZO", "TEST ERGOMETRICO", "ERGOMETRICO",
        "TEST CARDIOVASCOLARE", "HOLTER", "ENDOSCOPIA", "COLONSCOPIA",
        "GASTROSCOPIA", "EGDS", "ELETTROENCEFALOGRAMMA", "ELETTROMIOGRAFIA",
        "POTENZIALI EVOCATI", "SPIROMETRIA", "ANGIO-TC", "ANGIO-RM",
    ]
    if any(m in t for m in radiology_markers):
        return "radiology"
    if re.match(r"^(RM|TC|TAC|RX)\b", t):
        return "radiology"
    # Descriptive reports outside imaging (2026-11-26): instrumental and functional exams, specialist
    # visits, discharge letters. Written as narrative findings + conclusion, so they take the
    # descriptive analysis (category "radiology") — decided by the title group, not by keyword counts.
    descriptive_markers = [
        "VISITA", "CONSULENZA", "LETTERA", "RELAZIONE", "AUDIOMETR", "IMPEDENZOMETR", "POLISONNOGRAF",
        "BREATH TEST", "FONDO OCULARE", "CAMPO VISIVO", "TONOMETR", "UROFLUSSOMETR", "URODINAMIC",
        "MANOMETRI", "PH-METRI", "PHMETRI", "ELETTRO",
    ]
    if any(m in t for m in descriptive_markers) or re.search(r"\b(?:ECG|EEG|EMG|ENG)\b|(?:SCOPIA|GRAFIA|METRIA|GRAMMA)\b", t):
        return "radiology"

    return None


# Dashboard area of a report (filter "Categoria"): the specialty groups LexiCare analyses.
REPORT_AREAS = ("laboratorio", "radiologia", "cardiologia", "neurologia", "anatomia_patologica", "altro")
_AREA_CARDIO = re.compile(
    r"ecocardio|elettrocardio|\becg\b|holter|test da sforzo|ergometr|test cardiovascolare|cardiolog|"
    r"coronarogra|cardio[- ]?(?:tc|rm)|scintigrafia miocard|pressione arteriosa|pressorio|\bmapa\b", re.IGNORECASE)
_AREA_NEURO = re.compile(
    r"elettroencefal|\beeg\b|elettromiogra|\bemg\b|elettroneurogra|\beng\b|potenziali evocati|neurolog",
    re.IGNORECASE)
_AREA_OTHER = re.compile(          # descriptive reports that are not imaging: visits, letters, other functional exams
    r"visita|consulenza|lettera|relazione|audiometr|impedenzometr|polisonnograf|breath test|fondo oculare|"
    r"campo visivo|tonometr|uroflussometr|urodinamic|manometri|ph-?metri|spirometr|scopia\b|"
    r"non classificato|sconosciuto", re.IGNORECASE)


def report_area(title: str | None, category: str | None) -> str:
    """laboratorio / radiologia / cardiologia / neurologia / anatomia_patologica / altro (visits, letters,
    other functional exams, unclassified). The analysis category decides lab, pathology and imaging (many X-ray
    titles name only the body part: "TORACE"); the title picks out cardiology, neurology and the rest."""
    if category == "laboratory":
        return "laboratorio"
    if category == "pathology":
        return "anatomia_patologica"
    t = (title or "").strip()
    if t.lower() in _UNKNOWN_TITLES:
        return "altro"
    if _AREA_CARDIO.search(t):
        return "cardiologia"
    if _AREA_NEURO.search(t):
        return "neurologia"
    if category == "radiology" and not _AREA_OTHER.search(t):
        return "radiologia"
    return "altro"


def _lab_analytes(text_upper: str, keywords: list) -> int:
    """How many laboratory analyte / panel names the report contains (whole words)."""
    return sum(1 for k in keywords if re.search(r"(?<![A-Z])" + re.escape(k) + r"(?![A-Z])", text_upper))


def classify_report_type(text: str, exam_title: str = None, category_hint: str = None) -> str:
    """
    Classify medical reports into three main categories:
    - laboratory: structured lab tests with name-value pairs
    - radiology: imaging-based descriptive reports 
    - pathology: tissue/cell analysis descriptive reports
    """
    if category_hint:
        logger.info(f"Report classification: {category_hint} (from title pattern, no keyword scoring needed)")
        return category_hint

    text_upper = text.upper()
    title_upper = (exam_title or "").upper()
    
    # Laboratory report indicators (structured data with values)
    laboratory_keywords = [
        # Common lab test names
        "GLUCOSIO", "CREATININA", "UREA", "SODIO", "POTASSIO", "CALCIO",
        "EMOGLOBINA", "EMATOCRITO", "GLOBULI", "LEUCOCITI", "PIASTRINE",
        "WBC", "RBC", "HGB", "HCT", "PLT", "MCV", "MCH", "MCHC",
        "GOT", "GPT", "AST", "ALT", "BILIRUBINA", "ALBUMINA",
        "PROTEINE URINE", "SEDIMENTO", "ESTERASI", "NITRITI",
        "INR", "PTT", "PROTROMBINICA", "COAGULAZIONE",
        # Lab report headers
        "ESAME EMOCROMOCITOMETRICO", "CHIMICA CLINICA", "BIOCHIMICA",
        "ESAME CHIMICO FISICO", "FORMULA LEUCOCITARIA", "COAGULAZIONE",
        "SIEROLOGIA", "IMMUNOLOGIA", "ORMONI", "MARCATORI TUMORALI"
    ]
    
    # Radiology report indicators (imaging studies)
    radiology_keywords = [
        # Imaging modalities
        "RADIOGRAFIA", "ECOGRAFIA", "ECOCOLORDOPPLERGRAFIA", "DOPPLER",
        "TAC", "TC", "RISONANZA MAGNETICA", "RM", "RMN", 
        "MAMMOGRAFIA", "DENSITOMETRIA", "SCINTIGRAFIA", "TOMOSCINTIGRAFIA",
        "PET", "SPECT",
        # Imaging-specific terms
        "REFERTO RADIOLOGICO", "REFERTO DI RADIOLOGIA", "IMAGING",
        "CONTRASTO", "MDC", "MEZZO DI CONTRASTO",
        # Anatomical regions commonly imaged
        "TORACE", "ADDOME", "PELVI", "CRANIO", "ENCEFALO",
        "ARTI INFERIORI", "ARTI SUPERIORI", "TRONCHI SOVRAORTICI",
        # Imaging findings terminology
        "OPACITÀ", "ADDENSAMENTO", "VERSAMENTO", "MASSA", "NODULO",
        "STENOSI", "DILATAZIONE", "ISPESSIMENTO", "CALCIFICAZIONE",
        # Cardiology functional tests (no dedicated category — bucketed here,
        # consistent with ECG/Ecocolordoppler already falling under radiology)
        "TEST DA SFORZO", "TEST ERGOMETRICO", "ERGOMETRICO",
        "TEST CARDIOVASCOLARE", "TREADMILL", "TAPPETO ROTANTE",
        "CICLOERGOMETRO", "ELETTROCARDIOGRAMMA", "HOLTER"
    ]
    
    # Pathology report indicators (tissue/cellular analysis)
    pathology_keywords = [
        # Pathology procedures
        "ESAME ISTOLOGICO", "ESAME CITOLOGICO", "ESAME ANATOMO",
        "BIOPSIA", "AGOBIOPSIA", "PAP TEST", "CITOLOGIA",
        # Pathology staining and techniques
        "EMATOSSILINA", "H&E", "HE", "IMMUNOISTOCHIMICA",
        "COLORAZIONE", "PREPARATO ISTOLOGICO", "SEZIONI ISTOLOGICHE",
        # Pathology findings
        "DISPLASIA", "METAPLASIA", "NEOPLASIA", "CARCINOMA", "ADENOMA",
        "IPERPLASIA", "ATROFIA", "INFIAMMAZIONE CRONICA", "FIBROSI",
        # Pathology report headers
        "ANATOMIA PATOLOGICA", "REFERTO ISTOLOGICO", "REFERTO CITOLOGICO",
        "DIAGNOSI ISTOLOGICA", "DIAGNOSI CITOLOGICA", "REFERTO ANATOMO"
    ]
    
    # Strong radiology evidence: the radiation dose class (mandatory on X-ray/CT reports,
    # D.Lgs. 101/2020), a "Radiologia" header line, an X-ray title. Dental and spine X-rays
    # carry few imaging words but many numbers (dates, phones, request ids) that the
    # structured-data patterns below mistake for lab values.
    if re.search(r"\bCLASSE\s+(?:DI\s+)?DOSE\b", text_upper) or re.search(r"(?m)^\s*RADIOLOGIA\s*$", text_upper) \
            or re.search(r"^(?:RX|TC|TAC|RM|RMN|ECO)\b|ARCATE DENTARIE|DENTALSCAN|ORTOPANTOMOGRAF|RACHIDE|BACINO|"
                         r"PROIEZION|TELERADIOGRAF", title_upper):
        if not _lab_analytes(text_upper, laboratory_keywords):
            logger.info("Report classification: radiology (dose class / radiology header / X-ray title)")
            return "radiology"

    # Count keyword matches for each category
    lab_score = sum(1 for keyword in laboratory_keywords if keyword in text_upper or keyword in title_upper)
    radiology_score = sum(1 for keyword in radiology_keywords if keyword in text_upper or keyword in title_upper)  
    pathology_score = sum(1 for keyword in pathology_keywords if keyword in text_upper or keyword in title_upper)
    
    # Look for structured laboratory data patterns (strong indicator)
    lab_value_patterns = [
        r'\b[A-Z][A-Z\s]+\s*[:=]\s*[0-9]+[.,]?[0-9]*\s*[a-zA-Z/%]*',  # TEST: 123 mg/dl
        r'\b[A-Z]{2,}\s*[0-9]+[.,]?[0-9]*\s*[a-zA-Z/%]*',  # HGB 12.5 g/dl
        r'[0-9]+[.,]?[0-9]*\s*[-–]\s*[0-9]+[.,]?[0-9]*',  # Reference ranges
    ]
    
    structured_data_count = 0
    for pattern in lab_value_patterns:
        matches = re.findall(pattern, text)
        structured_data_count += len(matches)
    
    # Boost laboratory score only when there are NO strong radiology/pathology signals
    # (prevents ecography/TAC reports from being mis-classified due to measurements in text)
    # ... and only when the report names real laboratory analytes: numbers alone (dates,
    # phone numbers, request ids) are not lab values
    if structured_data_count >= 3 and radiology_score < 3 and pathology_score < 3 \
            and _lab_analytes(text_upper, laboratory_keywords):
        lab_score += 5
        logger.info(f"Found {structured_data_count} structured lab value patterns → boosting lab score")

    logger.info(f"Report classification scores - Lab: {lab_score}, Radiology: {radiology_score}, Pathology: {pathology_score}")

    # Structural guard: a real radiology/pathology signal always wins, regardless
    # of how high lab_score gets boosted above (e.g. by incidental demographic
    # numbers being mistaken for structured lab data). Radiology and pathology
    # are checked first, using their own unboosted scores; lab_score is only
    # consulted once neither of them shows a genuine signal.
    if radiology_score >= 2 and radiology_score >= pathology_score:
        return "radiology"
    elif pathology_score >= 2:
        return "pathology"
    elif lab_score >= 2 and _lab_analytes(text_upper, laboratory_keywords):
        return "laboratory"
    else:
        # Default classification logic based on content analysis
        if structured_data_count >= 2 and _lab_analytes(text_upper, laboratory_keywords):
            return "laboratory"
        elif any(term in text_upper for term in ["ECOGRAFIA", "RADIOGRAFIA", "TAC", "RISONANZA"]):
            return "radiology"
        elif any(term in text_upper for term in ["ISTOLOGICO", "CITOLOGICO", "BIOPSIA"]):
            return "pathology"
        else:
            # Default to radiology (not laboratory) for truly unclassified reports:
            # analyze_laboratory_report() expects real lab_values and produces a
            # broken analysis when there are none, whereas the radiology/generic
            # path degrades gracefully to a free-text LLM read.
            logger.warning("Unable to classify report type, defaulting to radiology")
            return "radiology"
