"""The Patient Summary returned to the caller (JSON schema v1) and its building blocks."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.1"           # 1.1: update rounds (new, sequence, origin "esterno")
STATUS_DRAFT = "BOZZA – non validata"
DISCLAIMER = ("Sintesi generata automaticamente da un sistema di intelligenza artificiale a partire dai "
              "documenti forniti. Ogni voce riporta il documento e la pagina di origine: verificarla "
              "sull'originale. Non sostituisce il giudizio del medico e non è valida finché un medico "
              "non la conferma.")
NOT_REPORTED = "Non riportato nei documenti forniti"


class Source(BaseModel):
    document_id: str
    document_title: Optional[str] = None
    document_date: Optional[str] = None
    page: Optional[int] = None           # PDF page / image = 1; None for DOCX, TXT
    locator: str                         # "pagina 2", "riga 14", "sezione «Anamnesi»"
    quote: str                           # verbatim text of the document


class Item(BaseModel):
    text: str
    date: Optional[str] = None           # as written in the document (dd/mm/yyyy)
    negated: bool = False                # the document states it is absent ("nega allergie")
    status: Optional[str] = None         # attivo / pregresso / ...
    details: dict[str, str] = Field(default_factory=dict)
    sources: list[Source] = Field(default_factory=list)   # empty only for an item added by the client
    # regole / AI: made by this service. esterno: received in the previous summary without an origin
    # (for example added by the doctor in the client's system); carried forward as received.
    origin: Literal["regole", "AI", "esterno"] = "esterno"
    new: bool = False                    # first appears in this update (only when a previous summary was sent)


class Section(BaseModel):
    key: str
    title: str
    loinc: Optional[str] = None
    mandatory: bool = False
    items: list[Item] = Field(default_factory=list)
    note: Optional[str] = None           # shown when the section has no item


class DocumentIdentity(BaseModel):
    """What tells whether a report sent later is already in the summary under another file (PLAN §1.1).
    Hashes only: no text and no identifier can be read back from them."""
    text_hash: Optional[str] = None      # SHA-256 of the words (layout, print stamps, page numbers ignored)
    fingerprint: Optional[str] = None    # MinHash of word 3-grams: "similar text" warnings only
    cda_set: Optional[str] = None        # CDA setId (shared by every version of one report), hashed
    cda_version: Optional[int] = None    # CDA versionNumber
    cda_replaces: list[str] = Field(default_factory=list)   # relatedDocument RPLC parents, hashed


class DocumentInfo(BaseModel):
    document_id: str
    sha256: str
    size_bytes: int
    format: str
    pages: int
    ocr_pages: list[int] = Field(default_factory=list)
    title: Optional[str] = None
    category: Optional[str] = None
    date: Optional[str] = None
    patient_check: Literal["corrisponde", "non verificabile"]
    identity: Optional[DocumentIdentity] = None
    replaced_by: Optional[str] = None    # document_id of a newer version of this report (CDA)


class ModelInfo(BaseModel):
    name: str
    version: str


class VerificationStats(BaseModel):
    proposed: int = 0                    # items the AI proposed
    kept: int = 0
    dropped: dict[str, int] = Field(default_factory=dict)   # reason → count (never the text)


class PatientSummary(BaseModel):
    schema_version: str = SCHEMA_VERSION
    status: str = STATUS_DRAFT
    disclaimer: str = DISCLAIMER
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    sequence: int = 1                    # 1 = first summary; +1 at each update with the previous summary
    model: Optional[ModelInfo] = None
    documents: list[DocumentInfo]
    sections: list[Section]
    warnings: list[str] = Field(default_factory=list)
    verification: VerificationStats = Field(default_factory=VerificationStats)
