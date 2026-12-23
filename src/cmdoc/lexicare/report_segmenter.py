# backend/core/report_segmenter.py
"""
From the extracted text of a report to its clinical body and its sentences, for any
hospital's layout (not only the templates seen so far).

Every later step works per sentence — the findings list, the DIAGNOSI checks, the measured
comparisons, the RAG index — so a header glued to a finding, two findings run together or
a sentence cut in two become errors everywhere. Only general layout signals are used:

  1. line kinds   administrative fields (identifiers, addresses, phones, dates, labels such
                  as "Sesso:", signatures, page numbers, dose class), all-capitals lines
                  (titles, names, centre headers), capitalised name/place lines, and content
  2. page repeats a run of 3+ header lines found again later is a page header: removed
  3. line wraps   a content line ending without punctuation joins the next one when the
                  next starts in lower case, or when the line is long (≥ 80 % of the
                  report's typical width — the PDF wrapped it); a short line is a sentence
                  (many reports put one finding per line without a full stop)
  4. sentences    split at . ; ! ? (abbreviations and initials protected), at bullets, and
                  at a capitalised word following a lower-case one — a full stop lost in
                  the PDF ("… regolare Ecostruttura disomogenea") — unless the word is an
                  eponym/proper name ("tipo 1A di Graf", "Bosniak") or follows a preposition
"""

from __future__ import annotations

import re
from typing import Optional

# ── 1. line kinds ────────────────────────────────────────────────────────────
# A line holding one of these is administrative from the marker on: findings may share a
# PDF line with a signature ("Ombra cardiaca nei limiti. FIRMATO DA …"), so text before
# the marker is kept.
_ADMIN = re.compile(
    r"[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]|\[paziente\]|\[CF\]|"                 # codice fiscale, de-identified
    r"codice fiscale|\bc\.\s?f\.|cod\.\s*fiscale|partita\s+iva|\bp\.\s?iva\b|\S+@\S+|www\.|"
    r"\bsesso\s*:|comune\s+(?:di\s+)?(?:nascita|residenza)|asl\s+(?:di\s+)?residenza|data\s+di\s+nascita|"
    r"\bnat[oa]\s+(?:a|il)\b|\bd\.\s?nasc|indirizzo\s*:|residenza\s*:|\bsig\.(?:ra)?\s|"
    r"richiest[ae]\s+(?:del|n)|richiedente|accett?azion|accettat[oa]\s+il|refertat[oa]\s+il|data\s+stampa|"
    r"\bpagina\s+\d|\bpag\.\s*\d|\bpage\s+\d|referto\s+n[.°]|n[.°]\s*referto|nosologico|provenienza\s*:|"
    r"\breparto\s*:|\bletto\s*:|"
    r"direttore|direzione\s+sanitaria|responsabile\s*:|sanitario\s+responsabile|presidio|ospedal|azienda\s+"
    r"(?:sanitaria|ospedaliera)|a\.?s\.?l\.?\s|\buoc\b|\bu\.o\.|centro\s+diagnostic|casa\s+di\s+cura|"
    r"poliambulatori|\bs\.?r\.?l\b|\bs\.?p\.?a\b|eseguit[oie]\s+presso|refertat[oie]\s+presso|"
    r"\btel(?:efono)?[.:]|\bfax[.:]|\bcod\.\s|\bcap\s+\d{5}|\b\d{5}\s*[-–]?\s*[A-Z]{2,}|"
    r"\b(?:via|viale|piazza|p\.zza|corso|c\.so|largo|contrada|loc\.)\s+[A-Z0-9][^.;]{0,40}?\d|"
    r"firmat[oa]|firma\s+digitale|validat[oa]|medico\s+radiologo|\bil\s+(?:medico\s+)?radiologo\b|"
    r"\bdr\.?\s?ssa\b|\bdr\.\s|\bdott\.|\bprof\.|\bn[°.]\s*iscr|\biscr\.|\balbo\b|ordine\s+dei\s+medici|"
    r"classe\s+(?:di\s+)?dose|d\.\s?lgs|esami\s+refertati|\bprestazion[ei]\b|"
    r"\[\s*\d{4,}\s*\]|\[\s*[A-Z]{2}\s+\d{3,}\s*\]|\butc\b|\d+\.\d{3}[A-Z][a-z]+.*\^|\^\s*$", re.I)
# Lines that are only a field label, a code or a date
_ADMIN_LINE = re.compile(
    r"^\W*(?:referto|esame|risultato|unita'?|riferimento|ras\b|sig\.?|c\.f\.?|quesito\s+diagnostico\s*:?.*|"
    r"\d[\d\s./:,-]*|[A-Z]{1,3}\s*-?\s*\d{2,}|\S+\s+li,?\s+\d{1,2}/\d{1,2}/\d{2,4}.*|.*\bli,\s+\d{1,2}/\d{1,2}/\d{2,4}.*)\W*$", re.I)
# The request reason is kept apart: it is why the exam was ordered, not a finding
_REQUEST = re.compile(r"^\W*quesito(?:\s+(?:diagnostico|clinico))?\s*:", re.I)
_FUNCTION = {"di", "del", "della", "dello", "dei", "degli", "delle", "da", "dal", "dalla", "a", "al", "alla", "ai",
             "in", "nel", "nella", "con", "per", "su", "sul", "sulla", "tra", "fra", "e", "ed", "o", "il", "lo", "la",
             "le", "gli", "un", "una", "sec", "secondo", "tipo", "classe", "grado", "stadio", "categoria", "sindrome",
             "morbo", "malattia", "segno", "manovra", "test", "scala", "classificazione", "sec.", "vs", "che", "come"}


def _letters_lower(line: str) -> int:
    """Lower-case letters in the line ("Carie in 27 e 43." → 7): prose has them, codes do not."""
    return len(re.findall(r"[a-zà-ÿ]", line or ""))


def line_kind(line: str) -> str:
    """'admin', 'title', 'request', 'content' or 'blank'."""
    s = (line or "").strip()
    if not s:
        return "blank"
    if _REQUEST.search(s):
        return "request"
    if _ADMIN_LINE.match(s):
        return "admin"
    m = _ADMIN.search(s)
    if m and _letters_lower(s[:m.start()]) < 8:
        return "admin"                       # the marker opens the line: an administrative line
    if not re.search(r"[a-zà-ÿ]", s):
        return "title"                       # all capitals: exam title, patient name, centre header
    words = re.findall(r"[A-Za-zÀ-ÿ'’]+", s)
    if words and 2 <= len(words) <= 5 and all(w[0].isupper() for w in words) and not s.endswith("."):
        return "title"                       # "Cavaliere Assunta", "Ecografia Addome Completo"
    if len(words) == 1 and words[0][0].isupper() and not s.endswith("."):
        return "single"                      # a header word ("Radiologia") or a one-word finding ("Edentulia")
    if _letters_lower(s) < 6:
        return "short"                       # codes, initials, numbers — or the end of a wrapped sentence
    return "content"


# A street address inside a line (a page footer glued to a finding): the span is removed,
# the finding after it is kept ("… Radiologia Via F. Pirozzi, 20 - Di volume aumentato …")
_ADDRESS_SPAN = re.compile(r"(?:\b[A-Z][a-zà-ÿ]+\s+)?\b(?:Via|Viale|Piazza|P\.zza|Corso|C\.so|Largo|Contrada)\s+"
                           r"(?:[A-Z][\w'’.]*\s+){0,4}?[A-Z][\w'’.]*,?\s*\d{1,4}\s*[-–]\s*")


def _cut_admin_tail(line: str) -> str:
    """Content before an administrative marker inside a content line."""
    line = _ADDRESS_SPAN.sub(" ", line).strip()
    m = _ADMIN.search(line)
    return line[:m.start()].rstrip(" -–,;") if m else line


# ── 2-3. body: page repeats removed, wrapped lines joined ────────────────────
_ENDS_SENTENCE = re.compile(r"[.;!?]\s*$")
_LABEL_PREFIX = re.compile(r"^\s*(?:referto|conclusion[ei]|esito|reperti)\s*:\s*", re.I)
_BULLET = re.compile(r"^\s*(?:[•●▪◦*]|-\s|–\s|\d+[.)]\s)")


def _page_repeats(lines: list[str], kinds: list[str]) -> set[int]:
    """Indexes of lines belonging to a page header repeated later in the document: a run of
    3+ consecutive lines all present in the first page's header block."""
    first_content = next((i for i, k in enumerate(kinds) if k == "content"), len(lines))
    header = {l.strip() for l in lines[:first_content] if l.strip()}
    drop, run = set(), []
    for i in range(first_content, len(lines)):
        if lines[i].strip() and lines[i].strip() in header:
            run.append(i)
            continue
        if not lines[i].strip() and run:
            run.append(i)
            continue
        if len([j for j in run if lines[j].strip()]) >= 3:
            drop.update(run)
        run = []
    if len([j for j in run if lines[j].strip()]) >= 3:
        drop.update(run)
    return drop


_DOSE_PREFIX = re.compile(r"^\s*classe\s+(?:di\s+)?dose[^:\n]*:\s*(?:[IVX]+|\d+|undefined)?\b\s*", re.I)


def _units(text: str) -> tuple[list[str], list[str]]:
    """(units, request lines): content lines with PDF line wraps joined."""
    lines = [_DOSE_PREFIX.sub("", l) for l in (text or "").replace("\r", "").split("\n")]
    kinds = [line_kind(l) for l in lines]
    repeated = _page_repeats(lines, kinds)
    # the body starts at the first line of prose (3+ words): a single capitalised word before it is a header
    body_start = next((i for i, (l, k) in enumerate(zip(lines, kinds))
                       if k == "content" and len(re.findall(r"[A-Za-zÀ-ÿ]{2,}", l)) >= 3), len(lines))
    anchor = next((i for i, l in enumerate(lines[:body_start])
                   if re.search(r"^\W*(?:referto|conclusion[ei]|esito)\W*$|ha\s+mostrato\s*:?\s*$", l, re.I)), None)
    if anchor is not None:
        body_start = anchor                  # "Referto" / "ha mostrato:" opens the body
    kinds = ["content" if k == "single" and i > body_start else ("title" if k == "single" else k)
             for i, k in enumerate(kinds)]
    content, request = [], []
    awaiting_value = False                  # "Quesito diagnostico:" with its value on the next line
    for i, (l, k) in enumerate(zip(lines, kinds)):
        if i in repeated or k == "blank":
            continue
        if k == "request":
            # only the request itself: a finding may follow on the same line ("Quesito: X. Enfisema …")
            parts = re.split(r"(?<=[.;])\s+(?=[A-ZÀ-Ý])", l.strip(), maxsplit=1)
            req, rest = parts[0], (parts[1] if len(parts) > 1 else "")
            request.append(req)
            awaiting_value = bool(re.search(r":\s*$", req))
            if rest and line_kind(rest) == "content":
                content.append(_cut_admin_tail(rest))
            continue
        if awaiting_value:
            awaiting_value = False
            if not re.match(r"^\W*(prestazion|referto\b)", l, re.I):
                request.append(l.strip())
                continue
        elif k == "content":
            kept = _LABEL_PREFIX.sub("", _cut_admin_tail(l.strip()))
            if _letters_lower(kept) >= 3:
                content.append(kept)
        elif k == "short" and content and not re.search(r"\d{1,2}/\d{1,2}/\d{2,4}|\d{4,}", l) and (
                content[-1].count("(") > content[-1].count(")") or
                (not _ENDS_SENTENCE.search(content[-1]) and re.match(r"^\s*[a-zà-ÿ(]", l))):
            content.append(l.strip())        # "(Bosniak" / "IIf)." — a wrapped sentence's last piece
    if not content:
        return [], request
    widths = sorted(len(l) for l in content)
    width = widths[int(0.9 * (len(widths) - 1))]
    units: list[str] = []
    for l in content:
        if units:
            prev = units[-1]
            joins = (prev.endswith("-") and re.search(r"[a-zà-ÿ]-$", prev)) or (
                re.match(r"^(?:in|con|e|ed|o|ma|di|del|della|a|al|alla|per|che|come|specie|soprattutto)\s", l)
                and not _BULLET.match(l)) or (       # a line opening with a joining word continues the sentence
                not _ENDS_SENTENCE.search(prev) and not prev.rstrip().endswith(":") and not _BULLET.match(l)
                and (re.match(r"^[a-zà-ÿ0-9(,]", l) or prev.count("(") > prev.count(")")
                     or (width >= 60 and len(prev) >= 0.8 * width)))
            if joins:
                units[-1] = prev[:-1] + l if prev.endswith("-") and re.search(r"[a-zà-ÿ]-$", prev) else f"{prev} {l}"
                continue
        units.append(l)
    return units, request


# ── 4. sentences ──────────────────────────────────────────────────────────────
_ABBREV = {"dr", "dott", "prof", "sig", "sigg", "es", "cfr", "art", "n", "nr", "pag", "vs", "ca",
           "s", "p", "c.a", "sec", "max", "min", "approx", "cd", "ant", "post",
           "sup", "inf", "lat", "med", "prox", "dist", "seg", "segm", "reg", "tr", "proiez"}
# Proper names and acronyms that follow a lower-case word inside a sentence
_EPONYMS = {"bosniak", "graf", "angle", "wirsung", "douglas", "morison", "glisson", "santorini", "vater", "oddi",
            "greulych", "greulich", "pyle", "kellgren", "lawrence", "gleason", "hounsfield", "doppler", "willis",
            "monro", "silvio", "luschka", "schmorl", "baker", "hoffa", "bankart", "haglund", "morton", "achille",
            "lisfranc", "lisfrang", "chopart", "colles", "barton", "smith", "bennett", "sudeck", "paget", "riedel",
            "spigelio", "bertin", "treitz", "meckel", "couinaud", "hill", "sachs", "tanner", "risser", "cobb",
            "tirads", "birads", "pirads", "lirads", "acr", "rx", "tc", "rm", "eco", "pet", "mdc", "turp", "quart",
            "omnipaque", "iomeron", "visipaque", "gadovist", "dotarem", "prohance", "multihance", "flair", "stir",
            "fse", "tse", "dwi", "adc", "kv", "mas", "ce", "fid", "fis", "lid", "lis", "lsd", "lss", "lm", "ldx",
            "qse", "qsi", "qie", "qii", "qqss", "ggo", "aaa", "vci", "vbp", "ami", "rvf", "avf"}


def _split_unit(u: str) -> list[str]:
    u = re.sub(r"(?i)\b(\w{3,}mente)(non|in|di|ed|con|a)\b", r"\1 \2", u)        # "Bilateralmentenon"
    u = re.sub(r"\s+", " ", u).strip()
    u = re.sub(r"(?<=[a-zà-ÿ0-9)])\s?\.(?=[A-ZÀ-Ý][a-zà-ÿ]{2,})", ". ", u)   # "contesto.Tiroide": a missing space
    out, start = [], 0
    for m in re.finditer(r";(?=\s)(?!\s*(?:in\s+particolare|specie|soprattutto|prevalentemente|di\s+cui|la\s+maggiore|"
                         r"il\s+maggiore|con\s+)\b)|[.!?](?=\s+[\"«'‘(]?[A-ZÀ-Ý0-9•–-])|\s(?=[•●▪◦]\s)", u):
        before = u[start:m.start()]
        last = re.findall(r"([A-Za-zÀ-ÿ.]+)$", before)
        tok = last[0].lower().rstrip(".") if last else ""
        if m.group(0) == "." and tok and (tok in _ABBREV or re.fullmatch(r"[a-zà-ÿ]", tok) or re.fullmatch(r"[A-Z]", last[0])):
            continue                                       # "Dr. Rossi", "G. Belfiore", "a dx. del…"
        out.append(u[start:m.end()].strip())
        start = m.end()
    out.append(u[start:].strip())
    final = []
    for s in out:                                           # a full stop the PDF lost: lower-case word + Capitalised word
        pieces, cut = [], 0
        for m in re.finditer(r"(?<=[a-zà-ÿ0-9%)])\s+([A-ZÀ-Ý][a-zà-ÿ'’]{2,})|(?<=,)\s+([A-ZÀ-Ý][a-zà-ÿ'’]{3,})(?=\s+[a-zà-ÿ])", s):
            word = m.group(1) or m.group(2)
            prev = re.findall(r"([A-Za-zÀ-ÿ.]+)\W*$", s[:m.start()])
            if word.lower() in _EPONYMS or (prev and prev[0].lower() in _FUNCTION) \
                    or s[:m.start()].count("(") > s[:m.start()].count(")"):
                continue
            pieces.append(s[cut:m.start()].strip())
            cut = m.start()
        pieces.append(s[cut:].strip())
        final += [p.strip(" •●▪◦-–") for p in pieces]
    return [s for s in final if _letters_lower(s) >= 3]


def segment(text: str) -> dict:
    """{'sentences': [...], 'body': str, 'request': [...]} for a report's extracted text."""
    units, request = _units(text)
    sentences = [s for u in units for s in _split_unit(u)]
    return {"sentences": sentences, "body": "\n".join(units), "request": request}


def sentences(text: str) -> list[str]:
    return segment(text)["sentences"]


def body(text: str) -> str:
    return segment(text)["body"]
