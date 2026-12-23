"""One request: 1–3 documents of one patient → draft Patient Summary (PLAN §4, steps 2–9).

With the previous summary (PLAN §1.1) the request is an update: only the new documents are read,
the old items are carried forward as received, and the result is the whole updated summary.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Optional, Union

from .extract import DocumentError, check_request_limits, extract
from .models import DocumentInfo, PatientSummary, VerificationStats
from .summarize.ai_extract import extract_sections
from .summarize.assemble import assemble, document_info
from .summarize.llm import LLMError, OllamaLLM
from .summarize.previous import known_hashes, load_previous, next_document_number
from .summarize.verify import Verifier, drop_cross_section_duplicates
from .understand import understand
from .understand.identity import compare
from .understand.patient import check_same_patient
from .understand.pseudonymize import Pseudonymizer

logger = logging.getLogger(__name__)


def _document_warnings(documents: list[DocumentInfo]) -> list[str]:
    """From the documents' metadata, numbered as in the summary's document list (old ones first),
    so the warnings of earlier documents stay true after an update."""
    out = []
    pos = {d.document_id: i for i, d in enumerate(documents, 1)}
    for i, d in enumerate(documents, 1):
        if d.replaced_by:
            out.append(f"Documento {i}: sostituito da una versione più recente (Documento {pos.get(d.replaced_by, '?')}). "
                       "Le sue voci restano nella sintesi: verificare quali siano ancora valide.")
        if d.patient_check == "non verificabile":
            out.append(f"Documento {i}: nessun codice fiscale trovato, appartenenza al paziente non verificabile.")
        if d.ocr_pages:
            out.append(f"Documento {i}: testo letto con OCR (pagine {', '.join(map(str, d.ocr_pages))}); "
                       "verificare i valori sull'originale.")
        if not d.date:
            out.append(f"Documento {i}: data non riconosciuta.")
    return out


def summarize(files: list[tuple[str, bytes]], patient_cf: Optional[str] = None,
              llm: Optional[OllamaLLM] = None, patient_name: Optional[str] = None,
              trace: Optional[list] = None,
              previous_summary: Union[bytes, str, PatientSummary, None] = None) -> PatientSummary:
    """files: (name, bytes) in the caller's order; names are never logged or returned.
    llm=None → only the rule-based sections (no AI).
    previous_summary: the last summary sent to the client, as JSON (or already parsed); trusted as
    received, never sent to the AI."""
    check_request_limits(files)
    prev = load_previous(previous_summary)

    round_warnings: list[str] = []
    seen = known_hashes(prev)
    new_files = []
    for n, (_name, data) in enumerate(files, 1):
        sha = hashlib.sha256(data).hexdigest()
        if sha in seen:
            round_warnings.append(f"File {n} della richiesta già presente nella sintesi (stesso file): ignorato.")
            continue
        seen.add(sha)
        new_files.append((n, data))

    all_facts = [(n, understand(extract(data, document_id=f"N{n}"))) for n, data in new_files]
    all_checks = check_same_patient([f.codice_fiscale for _, f in all_facts], patient_cf)

    # the same report under another file (PLAN §1.1, understand/identity.py)
    known: list[DocumentInfo] = [d.model_copy(deep=True) for d in prev.documents] if prev else []
    first = next_document_number(prev)
    facts, checks = [], []
    for (n, f), c in zip(all_facts, all_checks):
        f.doc.document_id = f"D{first + len(facts)}"
        info = document_info(f, c)
        m = compare(info, known)
        other = m.other + 1 if m.other is not None else None
        pct = f"{round(m.similarity * 100)}%" if m.similarity is not None else "?"
        if m.action == "skip_text":
            round_warnings.append(f"File {n} della richiesta: stesso testo del Documento {other} in un altro file: ignorato.")
            continue
        here = len(known) + 1
        if m.action == "replaces":
            known[m.other].replaced_by = info.document_id
        elif m.action == "older":                      # arrived after its newer version: kept, marked
            info.replaced_by = known[m.other].document_id
        elif m.action == "same_version":
            round_warnings.append(
                f"Documento {here}: stesso identificativo e versione CDA del Documento {other}, ma testo diverso "
                f"({pct} simile): verificare quale dei due sia corretto.")
        elif m.action == "declares_replace":
            round_warnings.append(
                f"Documento {here}: dichiara di sostituire il Documento {other} (CDA). Le voci del Documento {other} "
                "restano nella sintesi: verificare se sono ancora valide.")
        elif m.action == "similar":
            round_warnings.append(
                f"Documento {here}: stessa data e testo simile al Documento {other} ({pct}). Può essere lo stesso "
                "referto in un'altra copia o scansione, una versione corretta, oppure un esame diverso con testo "
                "simile (es. lato destro e sinistro): verificare.")
        known.append(info)
        facts.append(f)
        checks.append(c)

    ai_items: dict = {}
    stats = VerificationStats()
    model = prev.model if prev else None
    if llm is not None and facts:
        pseud = Pseudonymizer([patient_name] + [f.patient_name for f in facts])
        verifier = Verifier(pseud, trace)
        try:
            model = llm.info()
            for f in facts:
                for key, items in extract_sections(f, llm, pseud, verifier).items():
                    ai_items.setdefault(key, []).extend(items)
        except LLMError as e:
            round_warnings.append(f"Sezioni AI non disponibili: {e}")
        ai_items = drop_cross_section_duplicates(ai_items, verifier)
        stats = VerificationStats(proposed=verifier.proposed, kept=verifier.kept,
                                  dropped=dict(verifier.dropped) | {f"[corretto] {k}": v for k, v in verifier.adjusted.items()})
    elif llm is None and facts:
        round_warnings.append("Sezioni AI non compilate (elaborazione senza modello AI).")

    documents = known
    doc_order = {d.document_id: i for i, d in enumerate(documents)}
    sections = assemble(facts, ai_items, previous=prev.sections if prev else None, doc_order=doc_order,
                        warnings=round_warnings)
    return PatientSummary(model=model, documents=documents, sections=sections,
                          warnings=_document_warnings(documents) + round_warnings, verification=stats,
                          sequence=prev.sequence + 1 if prev else 1)


__all__ = ["summarize", "DocumentError"]
