"""Deterministic checks of every item the AI proposes (PLAN §4.8). An item is kept only if
its quote is in the document; numbers it states are in the quote; a negation it states is in the
quote (and one in the quote is not ignored); a problem is not a suspicion. Nothing is added."""

from __future__ import annotations

import re
from collections import Counter
from typing import Optional

from ..extract import ExtractedDocument
from ..lexicare.report_segmenter import line_kind
from ..models import Item, Source
from ..understand.locate import locate, normalize
from ..understand.pseudonymize import Pseudonymizer

_STOP = {"della", "delle", "dello", "degli", "nella", "nelle", "nello", "negli", "dalla", "dalle", "sono", "come",
         "anche", "circa", "presso", "dopo", "prima", "senza", "quale", "quali", "questo", "questa", "paziente",
         "riferisce", "riferita", "riferito", "presenta", "presenza", "storia", "pregresso", "pregressa",
         "con", "per", "dal", "del", "dei", "gli", "nel", "nei", "sul", "sui", "una", "uno", "non", "che", "tra",
         "fra", "alla", "allo", "agli", "alle", "nota", "noto"}
NEGATION = re.compile(
    r"\bnega\b|\bnegat[oaie]\b|\bnessun[ao]?\b|\bnulla\b|\bassent[ei]\b|\bassenza\b|\bmai\b|"
    r"\bnon\s+(?:sono\s+)?(?:not[ei]|riferit[ei]|segnalat[ei]|present[ei]|fuma\w*|fumat\w*|beve|assume|allergic\w*)\b|"
    r":\s*(?:no|nessuna?|negativ[oa])\b|\bnegativ[oaie]\s+per\b|\bfamiliarit[àa]\s+negativ\w*|"
    r"\bnon\s+(?:sono\s+)?evident\w*|\bnon\s+si\s+(?:apprezz|osserv|rilev|evidenz)\w*", re.I)
SUSPECT = re.compile(r"\bsospett\w*|\bdubbi\w*|da\s+escludere|per\s+escludere|\?|\br/o\b|diagnosi\s+differenziale|"
                     r"\bipotesi\b|\bverosimil\w*|\bprobabil\w*|\bpossibil\w*", re.I)
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
# a laboratory row "Emoglobina 11,2 g/dL 12,0 - 16,0": the rules already list it under the investigations
# (also "Proteine: 30 * mg/dl (0 - 10)", "Emoglobina: 0,03 * mg/dl (ASSENTE)", a value starred by the laboratory)
_LAB_ROW = re.compile(
    r"\d+(?:[.,]\d+)?\s*\*?\s*[a-zµ%]*(?:/[a-z0-9]+)?\s*(?:\(?\s*\d+(?:[.,]\d+)?\s*[-–]\s*\d+(?:[.,]\d+)?\s*\)?|"
    r"\(\s*(?:assent[ei]|negativ[oi]|positiv[oi]|present[ei]|tracce|abnormale)\s*\))|\d+(?:[.,]\d+)?\s*\*", re.I)
# closed-topic sections: the quote must name the topic (seen: allergies proposed as lifestyle)
SECTION_CUES = {
    "allergie": re.compile(r"allerg|intolleran|ipersensib|reazion|anafilass|orticari", re.I),
    "stile_di_vita": re.compile(r"fum|sigar|tabac|alcol|vino|birra|bevand|attivit\w*\s+fisic|sport|sedentar|cammin|"
                                r"esercizi|dieta|aliment|sostanz|drog|stupefac|cannab|cocain|eroin|caff|lavor|profession", re.I),
    "vaccinazioni": re.compile(r"vaccin|richiam|immunizz|antinfluenzal|anti-?covid|antitetanic|profilassi", re.I),
    "gravidanze": re.compile(r"gravid|\bpart[oi]\b|abort|gestaz|cesare|puerper|\w+para\b|\bivg\b", re.I),
    "stato_paziente": re.compile(r"autonom|deambul|allettat|cammin|carrozzin|dipenden|cognitiv|orientat|vigile|"
                                 r"collaborant|demenz|barthel|karnofsky|ecog|funzional|disabilit|invalid|assistenz|"
                                 r"bastone|deambulatore|igiene|alimentazione|vestir", re.I),
    # a care plan is a recommendation (seen on a real report: two normal findings proposed as a plan)
    "piani_di_cura": re.compile(r"consigli|utile|necessari|controll|follow|programm|prosegu|indica|rivalut|visit|esam|"
                                r"appuntament|eseguire|raccomand|suggeri|prescri|terapi|integra|approfond|monitor|"
                                r"ripet|sospend|dieta|spirometr|ecografi|\btc\b|\brm\b|\brx\b", re.I),
    "anamnesi_familiare": re.compile(r"padre|madre|fratell|sorell|figli|nonn|\bzi[oaie]\b|familiar|genitor|cugin|"
                                     r"parent|famiglia|gemell", re.I),
}
_DATE_LIKE = re.compile(r"\d")
# A quote that is only a personal-data placeholder: on real reports the models quoted the patient's name
# line ("[PAZIENTE_1]") as a procedure or a problem; it was found in the text, and the restored item
# showed the patient's name as a clinical item (6 items, MODEL_COMPARISON_RESULTS §8).
_PLACEHOLDER = re.compile(r"\[(?:CF|PAZIENTE|EMAIL|TELEFONO|INDIRIZZO)_\d+\]")

# ── The report's own exam is not a procedure ─────────────────────────────────────────────────────
# On real radiology reports the models listed the exam itself as a performed procedure: its heading
# ("RX GINOCCHIO L.L.", "TC TORACE [code] Classe dose: …") or its technique line ("Esame TC del torace
# eseguito senza iniezione di mdc e.v."). MedGemma 2's 12 wrong items of 60, LexiCare's MedGemma's 10
# (MODEL_COMPARISON_RESULTS §3, §8). The exam is already in the summary: the document under "Visite e
# ricoveri", its findings under "Indagini". Only exam reports have an own exam; letters are not touched.
_EXAM_WORD = re.compile(
    r"\b(?:rx|tc|tac|rm|rmn|pet|moc|opt|dexa|eco|ecograf\w*|ecotomograf\w*|ecocolor\w*|\w*doppler|mammograf\w*|"
    r"tomosintesi|radiograf\w*|scintigraf\w*|ortopantomograf\w*|densitometria\s+ossea|angio-?(?:tc|rm)|uro-?(?:tc|rm)|"
    r"colangio-?rm|entero-?(?:tc|rm)|cone[\s-]?beam|(?<!in )esame|indagine|studio)\b|\bproiezion\w*|"
    r"(?<!\w)[al]\.\s?[lp]\.|classe\s+(?:di\s+)?dose|mezzo\s+di\s+contrasto|\bm\.?d\.?c\b", re.I)
# How the exam was done: only the report's own exam is described this way
_TECHNIQUE = re.compile(
    r"\beseguit[oa]|\beffettuat[oa]|\bacquisi(?:t|zion)\w*|\bscansion\w*|\bsequenz\w*|\bproiezion\w*|\btecnica\b|"
    r"apparecchiatur\w*|multistrato|multidetettor\w*|\bspiral[ei]\b|\bmpr\b|\bmip\b|"
    r"\b(?:con|senza|dopo|previa)\s+(?:e\s+con\s+)?(?:la\s+)?(?:(?:somministrazione|iniezione|infusione)\s+)?"
    r"(?:e\.?v\.?\s+)?(?:di\s+)?(?:mdc|m\.d\.c|mezzo\s+di\s+contrasto|contrasto)", re.I)
# Any sign of a real procedure keeps the item: missing an exam heading costs one wrong line, dropping a
# surgery would lose a fact. Words that are also findings ("displastico", "placca", "infiltrazione") are
# written narrowly or left out.
_INTERVENTION = re.compile(
    r"intervent|chirurg|operat(?!or)|\w+(?<!ana)tomi[ae]\b|tomizzat|resez|resecat|asporta|exeresi|enucleaz|amputa|ablat|ablaz|"
    r"(?:angio|artro|vertebro|cifo|legamento|tendino|pielo|ernio|valvulo|anulo|addomino|mammo|rino|uretro)plastic|"
    r"\bplastica\b|\w+pessia\b|artrodesi|stabilizzazion|protesi|impiant|osteosintesi|mezz\w*\s+di\s+sintesi|chiodo|"
    r"fissator|cerchiaggio|cerclage|\bclip\b|stent|by-?pass|\bpta\b|ptca|embolizz|\btace\b|radiofrequenz|biops|"
    r"agoaspir|\bfnab?\b|citolog|istolog|drenagg|drenat|cannula|cateter|\bpicc\b|\bcvc\b|port-?a-?cath|"
    r"pace-?maker|\bpmk\b|defibrillat|centesi|endoscop|colonscop|gastroscop|\begds\b|broncoscop|cistoscop|"
    r"isteroscop|laparoscop|toracoscop|artroscop|\bvl[sc]\b|robotic|coronarograf|cateterism|trapiant|dialisi|"
    r"fistola\s+artero|shunt|derivazion|filtro\s+cavale|sutur|riduzione\s+(?:cruenta|incruenta)|innest|"
    r"sostituzion|posizionament|posizionat|radioterap|chemioterap|terapi|trattament|litotris|\btur[pbv]\b|"
    r"legatura|sclerotera|gess|tutore|immobilizz|esiti", re.I)
# Another exam (an earlier one, a comparison) or a recommended one is not the report's own exam
_OTHER_EXAM = re.compile(r"precedent|pregress|gi[àa]\s+(?:eseguit|effettuat)|in\s+data|\bdel\s+\d|\bnel\s+\d{4}|"
                         r"anni\s+fa|mesi\s+fa|confront|rispetto\s+a|consigli|suggeri|indicat|utile|opportun|"
                         r"da\s+eseguire|programmat|raccomand|richiedere|si\s+propone|eventuale", re.I)
_DATE = re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b")
_HEADING_KINDS = {"title", "admin", "short", "single"}


def _quote_lines(quote: str, page_text: str, first_line: int) -> list[str]:
    """The page lines the quote spans, from the line `locate` found it on."""
    nq, out = normalize(quote), []
    for line in page_text.split("\n")[max(first_line - 1, 0):]:
        out.append(line)
        if nq in normalize(" ".join(out)):
            break
    return out


def own_exam_signal(text: str, quote: str, lines: list[str], title: Optional[str],
                    doc_date: Optional[str]) -> Optional[str]:
    """Why a proposed procedure is the exam the report itself describes ("heading", "title",
    "technique"), or None. Never when the item shows any sign of an intervention, or points to another
    exam (earlier, compared, recommended)."""
    both = f"{text} {quote}"
    if _INTERVENTION.search(both) or _OTHER_EXAM.search(quote):
        return None
    exam_word = bool(_EXAM_WORD.search(both))
    title_words = {w[:5] for w in _words(title or "")}
    quote_words = {w[:5] for w in _words(quote)}
    if lines and all(line_kind(l) in _HEADING_KINDS for l in lines if l.strip()):
        # a heading, code or dose line; some headings name only the body part ("SPALLA DESTRA")
        names_title = bool(title_words and quote_words) and 2 * len(quote_words & title_words) >= len(quote_words)
        return "heading" if exam_word or names_title else None
    if not exam_word or any(d != (doc_date or "") for d in _DATE.findall(quote)):
        return None
    if title_words and title_words <= quote_words and len(quote_words - title_words) <= 1:
        return "title"                                           # "Ecografia dell'addome superiore."
    return "technique" if _TECHNIQUE.search(quote) else None     # "Esame eseguito senza mdc"


def own_exam(text: str, quote: str, lines: list[str], title: Optional[str], doc_date: Optional[str]) -> bool:
    """True if a proposed procedure is the exam the report itself describes, not something done to the
    patient (see own_exam_signal)."""
    return own_exam_signal(text, quote, lines, title, doc_date) is not None


def _words(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-zà-ÿ]{3,}", normalize(s)) if w not in _STOP]


def _grounded(text: str, quote: str) -> bool:
    ws = _words(text)
    if not ws:
        return True
    qs = {w[:5] for w in _words(quote)}
    return sum(w[:5] in qs for w in ws) / len(ws) >= 0.5


def _status_grounded(status: str, quote: str) -> bool:
    """A status ("pregresso", "in corso") is kept only if its own words are in the quote: the general
    check ignores such words, and "pregresso" was put on a hypertension "in trattamento"."""
    ws = re.findall(r"[a-zà-ÿ]{3,}", normalize(status))
    qs = {w[:5] for w in re.findall(r"[a-zà-ÿ]{3,}", normalize(quote))}
    return bool(ws) and sum(w[:5] in qs for w in ws) / len(ws) >= 0.5


def _support(text: str, quote: str) -> str:
    """The sentences of the quote that carry the item. A quote may run on into the next sentence
    ("frattura composta del radio. Da escludere lesione legamentosa"): its words do not apply."""
    sents = [x for x in re.split(r"(?<=[.;])\s+", quote) if x.strip()]
    hits = [x for x in sents if _grounded(text, x)]
    return " ".join(hits) if hits else quote


def _numbers(s: str) -> set[str]:
    return {n.replace(",", ".").rstrip("0").rstrip(".") if "." in n.replace(",", ".") else n
            for n in _NUM.findall(s or "")}


def _verbatim_part(quote: str, text: str, numbers: set[str], pdoc: ExtractedDocument,
                   prefer: Optional[int]) -> Optional[tuple]:
    words = quote.split()
    pages = [normalize(p.text) for p in pdoc.pages]
    for size in range(len(words) - 1, 2, -1):
        for start in range(len(words) - size + 1):
            part = " ".join(words[start:start + size])
            if not any(normalize(part) in p for p in pages) or not _grounded(text, part) or not numbers <= _numbers(part):
                continue
            loc = locate(part, pdoc, prefer_page=prefer)
            if loc is not None:
                return part, loc
    return None


# Duplicates across sections: an item already kept in a more specific section (the model also put
# "Esiti di colecistectomia" under problems, an allergy under lifestyle, a drug under care plans).
_PRIORITY = ["allergie", "vaccinazioni", "protesi_ausili", "procedure", "terapie", "stile_di_vita", "gravidanze",
             "stato_paziente", "problemi", "piani_di_cura"]


def drop_cross_section_duplicates(ai_items: dict[str, list[Item]], verifier: "Verifier") -> dict[str, list[Item]]:
    """Drop an item whose text contains the text of an item kept in a section earlier in _PRIORITY.
    Family history is never a source: "diabete" of the mother is not the patient's."""
    def norm(t: str) -> str:
        return " " + re.sub(r"[^\w]+", " ", normalize(t)).strip() + " "
    out: dict[str, list[Item]] = {k: list(v) for k, v in ai_items.items()}
    for i, sec in enumerate(_PRIORITY):
        higher = [(norm(it.text), it.negated) for s in _PRIORITY[:i] for it in out.get(s, [])]
        keep = []
        for it in out.get(sec, []):
            t = norm(it.text)
            if any(len(h.strip()) >= 6 and h in t and neg == it.negated for h, neg in higher):
                verifier.kept -= 1
                verifier._section, verifier._raw = sec, {"testo": it.text}
                verifier._drop("già presente in un'altra sezione")
            else:
                keep.append(it)
        out[sec] = keep
    return out


class Verifier:
    def __init__(self, pseud: Pseudonymizer, trace: Optional[list] = None):
        """trace: a list that receives (section, reason, proposed item) for each drop and correction —
        for evaluation on synthetic data only; it holds document text, so it is never logged."""
        self.pseud = pseud
        self.trace = trace
        self.dropped: Counter = Counter()
        self.adjusted: Counter = Counter()
        self.proposed = 0
        self.kept = 0

    def check(self, section: str, raw: dict, doc: ExtractedDocument, pdoc: ExtractedDocument,
              page_of_marker: dict[int, Optional[int]], doc_title: Optional[str], doc_date: Optional[str],
              exam_findings: Optional[list[str]] = None, exam_report: bool = False) -> Optional[Item]:
        """exam_findings: for an exam report, LexiCare's abnormal findings of the document. A problem
        must be one of them (seen on real reports: "Ombra cardiaca nei limiti" and the request reason
        "Quesito diagnostico: …" proposed as problems).
        exam_report: the document is an exam report (not a letter, visit or laboratory report), so the
        exam it describes is not a procedure (see own_exam)."""
        self.proposed += 1
        self._section, self._raw = section, raw
        quote = " ".join(str(raw.get("citazione") or "").split())
        text = " ".join(str(raw.get("testo") or "").split())
        negated = bool(raw.get("negato"))
        if len(quote) < 3:
            return self._drop("citazione mancante")
        if _PLACEHOLDER.search(quote) and not re.search(r"[A-Za-zÀ-ÿ]{2,}", _PLACEHOLDER.sub(" ", quote)):
            return self._drop("la citazione contiene solo dati personali")
        marker = raw.get("pagina") if isinstance(raw.get("pagina"), int) else None
        prefer = page_of_marker.get(marker) if marker else None
        details = {k: " ".join(str(raw.get(k) or "").split()) for k in ("dose", "frequenza", "stato") if raw.get(k)}
        stated_numbers = _numbers(text) | _numbers(details.get("dose", "")) | _numbers(details.get("frequenza", ""))
        loc = locate(quote, pdoc, prefer_page=prefer)
        if loc is None:
            # the model glued a heading to a line that does not follow it ("Terapia alla dimissione: -
            # Metformina …"): keep the longest verbatim part, if it alone carries the item and its numbers
            part = _verbatim_part(quote, text, stated_numbers, pdoc, prefer) if text else None
            if part is None:
                return self._drop("citazione non trovata nel documento")
            quote, loc = part
            self._adjust("citazione ridotta alla parte presente nel documento")
        if not text or not _grounded(text, quote):
            text = quote                                         # show the document's own words
            self._adjust("testo sostituito dalla citazione")
        if not stated_numbers <= _numbers(quote):
            return self._drop("numero non presente nella citazione")
        if "stato" in details and not _status_grounded(details["stato"], quote):
            del details["stato"]
            self._adjust("stato non nella citazione")
        support = _support(text, quote)
        if section != "terapie" and _LAB_ROW.search(support):     # a posology "5 mg (1-0-0)" is not one
            return self._drop("valore di laboratorio (già nelle indagini)")
        if section in SECTION_CUES and not SECTION_CUES[section].search(quote):
            return self._drop("voce non pertinente alla sezione")
        if section == "procedure" and exam_report and own_exam(
                text, quote, _quote_lines(quote, pdoc.pages[loc.page_index].text, loc.line), doc_title, doc_date):
            return self._drop("è l'esame del referto stesso, non una procedura")
        if negated and not NEGATION.search(quote):
            return self._drop("negazione non presente nella citazione")
        if not negated and NEGATION.search(support) and section in (
                "allergie", "anamnesi_familiare", "stile_di_vita", "problemi", "vaccinazioni", "gravidanze",
                "protesi_ausili", "terapie"):
            if NEGATION.search(text):                            # "Non beve alcolici": the item says it itself
                negated = True
                self._adjust("negazione presa dal testo")
            elif section in ("allergie", "anamnesi_familiare") or not _grounded(text, re.split(NEGATION, support)[0] + " "):
                return self._drop("la citazione esprime una negazione")
        if section == "problemi" and SUSPECT.search(support):
            return self._drop("diagnosi sospetta o da escludere")
        if section == "problemi" and exam_findings is not None and not any(
                _grounded(text, f) for f in exam_findings):
            return self._drop("non è un reperto anomalo del referto")
        date = " ".join(str(raw.get("data") or "").split()) or None
        if date and (not _DATE_LIKE.search(date) or normalize(date) not in normalize(quote)):
            date = None
            self._adjust("data non nella citazione")

        restored_quote = self.pseud.restore(quote)
        loc_orig = locate(restored_quote, doc, prefer_page=loc.page) or loc
        self.kept += 1
        return Item(text=self.pseud.restore(text), date=date, negated=negated, status=details.pop("stato", None),
                    details=details, origin="AI",
                    sources=[Source(document_id=doc.document_id, document_title=doc_title, document_date=doc_date,
                                    page=loc_orig.page, locator=loc_orig.locator, quote=restored_quote)])

    def _drop(self, reason: str) -> None:
        self.dropped[reason] += 1
        if self.trace is not None:
            self.trace.append((self._section, reason, dict(self._raw)))
        return None

    def _adjust(self, reason: str) -> None:
        self.adjusted[reason] += 1
        if self.trace is not None:
            self.trace.append((self._section, "[corretto] " + reason, dict(self._raw)))
