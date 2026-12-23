"""HL7 CDA R2 (XML) → text per section, plus the header fields the document states.

Parsed with defusedxml: DTDs and entities are refused (no XXE, no entity expansion).
Each body section becomes one "page" labelled with its title, so a citation reads
"sezione «Terapia farmacologica»". A non-XML body holding a PDF is read as that PDF.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Optional

from defusedxml import ElementTree as ET

from ..config import settings
from . import DocumentError, Page

NS = "{urn:hl7-org:v3}"
CF_OID = "2.16.840.1.113883.2.9.4.3.2"        # Italian codice fiscale
_BLOCK = {"paragraph", "item", "tr", "caption", "br", "content_block", "list", "table", "thead", "tbody"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _narrative(elem) -> str:
    """CDA narrative block → text with one line per paragraph / list item / table row."""
    out: list[str] = []

    def walk(e):
        name = _local(e.tag)
        if name in ("td", "th"):
            out.append((e.text or "") + "".join(_inline(c) for c in e) + "  ")
            if e.tail:
                out.append(e.tail)
            return
        if e.text:
            out.append(e.text)
        for c in e:
            walk(c)
        if name in _BLOCK:
            out.append("\n")
        if e.tail:
            out.append(e.tail)

    def _inline(e) -> str:
        return (e.text or "") + "".join(_inline(c) for c in e) + (e.tail or "")

    walk(elem)
    lines = [" ".join(l.split()) for l in "".join(out).split("\n")]
    return "\n".join(l for l in lines if l)


def _date(value: Optional[str]) -> Optional[str]:
    v = (value or "").strip()
    if len(v) >= 8 and v[:8].isdigit():
        return f"{v[6:8]}/{v[4:6]}/{v[0:4]}"
    return None


def _sections(parent, depth: int = 0) -> list[tuple[str, str]]:
    found = []
    for comp in parent.findall(f"{NS}component"):
        sec = comp.find(f"{NS}section")
        if sec is None:
            continue
        title = " ".join((sec.findtext(f"{NS}title") or "").split())
        code = sec.find(f"{NS}code")
        if not title and code is not None:
            title = code.get("displayName") or code.get("code") or ""
        text_el = sec.find(f"{NS}text")
        body = _narrative(text_el) if text_el is not None else ""
        if body:
            found.append((title or f"sezione {len(found) + 1}", body))
        found.extend(_sections(sec, depth + 1))
    return found


def _hid(e) -> Optional[str]:
    """An HL7 II (root + extension) → a hash: only equality is needed, the identifier is never kept."""
    if e is None or not (e.get("root") or e.get("extension")):
        return None
    return hashlib.sha256(f"{e.get('root') or ''}|{e.get('extension') or ''}".encode()).hexdigest()[:32]


def cda_identity(root) -> dict:
    """The document's official identity (CDA R2 header): setId is shared by every version of one
    report, versionNumber orders them, relatedDocument RPLC names the version it replaces.
    Some producers keep id == setId for every version, so a version is (setId, versionNumber)."""
    ver = root.find(f"{NS}versionNumber")
    try:
        version = int(ver.get("value")) if ver is not None else None
    except (TypeError, ValueError):
        version = None
    replaces = []
    for rd in root.findall(f"{NS}relatedDocument"):
        if (rd.get("typeCode") or "").upper() == "RPLC":
            parent = rd.find(f"{NS}parentDocument")
            if parent is not None:
                replaces += [h for h in (_hid(parent.find(f"{NS}setId")), _hid(parent.find(f"{NS}id"))) if h]
    out = {"cda_set": _hid(root.find(f"{NS}setId")) or _hid(root.find(f"{NS}id")), "cda_version": version,
           "cda_replaces": sorted(set(replaces))}
    return out if out["cda_set"] else {}


def cda_identity_from_bytes(raw: bytes) -> dict:
    """Identity of a CDA given as bytes (a CDA embedded in a PDF); {} if it is not a CDA."""
    try:
        root = ET.fromstring(raw, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception:
        return {}
    return cda_identity(root) if _local(root.tag) == "ClinicalDocument" else {}


def extract_cda(data: bytes) -> tuple[list[Page], dict]:
    try:
        root = ET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception as e:
        raise DocumentError("XML CDA2 non valido o con costrutti non ammessi (DTD/entità).") from e
    if _local(root.tag) != "ClinicalDocument":
        raise DocumentError("Il file XML non è un ClinicalDocument CDA2.")

    header: dict = {"title": " ".join((root.findtext(f"{NS}title") or "").split()) or None,
                    "identity": cda_identity(root)}
    eff = root.find(f"{NS}effectiveTime")
    header["date"] = _date(eff.get("value") if eff is not None else None)
    role = root.find(f"{NS}recordTarget/{NS}patientRole")
    if role is not None:
        for i in role.findall(f"{NS}id"):
            if i.get("root") == CF_OID and i.get("extension"):
                header["codice_fiscale"] = i.get("extension").strip().upper()
        name = role.find(f"{NS}patient/{NS}name")
        if name is not None:
            given = " ".join(" ".join(g.itertext()) for g in name.findall(f"{NS}given"))
            family = " ".join(" ".join(f.itertext()) for f in name.findall(f"{NS}family"))
            header["patient_name"] = " ".join(f"{family} {given}".split()) or None

    pages: list[Page] = []
    body = root.find(f"{NS}component/{NS}structuredBody")
    if body is not None:
        for n, (title, text) in enumerate(_sections(body), 1):
            pages.append(Page(n, f"{title}\n{text}", False, f"sezione «{title}»"))
    else:
        nxb = root.find(f"{NS}component/{NS}nonXMLBody/{NS}text")
        if nxb is not None and (nxb.get("mediaType") or "").lower() == "application/pdf":
            raw = base64.b64decode("".join(nxb.itertext()), validate=False)
            if len(raw) > settings.max_total_bytes:
                raise DocumentError("PDF incorporato nel CDA oltre il limite di dimensione.")
            from .pdf import extract_pdf
            pages = extract_pdf(raw)
    if header.get("title") and pages:
        pages[0].text = f"{header['title']}\n{pages[0].text}"
    return pages, header
