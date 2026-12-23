"""Patient Summary → a self-contained HTML page, ready to show. Every value is escaped."""

from __future__ import annotations

from html import escape as e

from ..models import Item, PatientSummary
from .verify import NEGATION

_CSS = """
body{font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1d2433;max-width:980px;margin:0 auto;padding:24px 16px;background:#fff}
h1{font-size:1.5rem;margin:0 0 4px} h2{font-size:1.1rem;margin:28px 0 8px;border-bottom:2px solid #d8dee9;padding-bottom:4px}
.badge{display:inline-block;background:#fff3cd;color:#7a4b00;border:1px solid #f0c36d;border-radius:4px;padding:2px 8px;font-weight:600}
.disc{background:#f5f7fa;border-left:4px solid #8a99b3;padding:8px 12px;margin:12px 0;font-size:.92rem}
.loinc{color:#6b778c;font-weight:400;font-size:.85rem} .note{color:#6b778c;font-style:italic}
ul{padding-left:20px} li{margin:6px 0} .neg{color:#0b6b3a} .meta{color:#6b778c;font-size:.85rem}
.src{font-size:.82rem;color:#4a5568;margin-left:4px} .src q{font-style:italic}
table{border-collapse:collapse;width:100%;font-size:.88rem} td,th{border:1px solid #d8dee9;padding:4px 8px;text-align:left}
.warn{color:#8a1c1c} .ai{font-size:.7rem;border:1px solid #b8c2d6;border-radius:3px;padding:0 4px;color:#4a5568}
.new{font-size:.7rem;background:#e3f1ff;border:1px solid #7fb3e6;border-radius:3px;padding:0 4px;color:#0b4f8a;font-weight:600}
"""


def _item(it: Item, doc_no: dict[str, int], replaced: frozenset = frozenset()) -> str:
    # "Non beve alcolici" already says it; "allergie" negated needs the word
    prefix = it.negated and not NEGATION.search(it.text)
    head = ("<span class='neg'>Assente / negato: </span>" if prefix else "") + e(it.text)
    extra = []
    if it.date:
        extra.append(e(it.date))
    if it.status:
        extra.append(e(it.status))
    for k in ("dose", "frequenza"):
        if it.details.get(k):
            extra.append(f"{e(k)}: {e(it.details[k])}")
    if it.details.get("fuori_riferimento") == "sì":
        extra.append("<b>fuori riferimento</b>" + (f" (rif. {e(it.details.get('riferimento', ''))})" if it.details.get("riferimento") else ""))
    srcs = "; ".join(
        f"Doc. {doc_no.get(s.document_id, '?')}" + (" <b>(versione sostituita)</b>" if s.document_id in replaced else "")
        + f", {e(s.locator)}" + (f": <q>{e(s.quote)}</q>" if s.quote and s.quote != it.text else "")
        for s in it.sources) or "non indicata (voce ricevuta con la sintesi precedente)"
    tag = (" <span class='new'>nuovo</span>" if it.new else "") + (" <span class='ai'>AI</span>" if it.origin == "AI" else "")
    return (f"<li>{head}{tag}" + (f" <span class='meta'>· {' · '.join(extra)}</span>" if extra else "")
            + f"<br><span class='src'>Fonte: {srcs}</span></li>")


def render_html(s: PatientSummary) -> str:
    doc_no = {d.document_id: i for i, d in enumerate(s.documents, 1)}
    replaced = frozenset(d.document_id for d in s.documents if d.replaced_by)
    rows = "".join(
        f"<tr><td>{i}</td><td>{e(d.title or '—')}"
        + (f" <b>(sostituito dal Doc. {doc_no.get(d.replaced_by, '?')})</b>" if d.replaced_by else "") + "</td>"
        f"<td>{e(d.date or '—')}</td><td>{e(d.format)}</td>"
        f"<td>{d.pages}</td><td>{e(d.patient_check)}</td><td>{e(', '.join(map(str, d.ocr_pages)) or '—')}</td></tr>"
        for i, d in enumerate(s.documents, 1))
    parts = [f"<!doctype html><html lang='it'><head><meta charset='utf-8'><title>Patient Summary – bozza</title>"
             f"<style>{_CSS}</style></head><body>",
             "<h1>Patient Summary</h1>",
             f"<span class='badge'>{e(s.status)}</span>"
             + (f" <span class='meta'>aggiornamento n. {s.sequence - 1} · le voci <span class='new'>nuovo</span> "
                "vengono dai documenti aggiunti ora</span>" if s.sequence > 1 else ""),
             f"<div class='disc'>{e(s.disclaimer)}</div>",
             "<h2>Documenti utilizzati</h2><table><tr><th>#</th><th>Documento</th><th>Data</th><th>Formato</th>"
             f"<th>Pagine</th><th>Paziente</th><th>Pagine con OCR</th></tr>{rows}</table>"]
    if s.warnings:
        parts.append("<ul>" + "".join(f"<li class='warn'>{e(w)}</li>" for w in s.warnings) + "</ul>")
    for sec in s.sections:
        code = f" <span class='loinc'>LOINC {e(sec.loinc)}</span>" if sec.loinc else ""
        parts.append(f"<h2>{e(sec.title)}{code}</h2>")
        if sec.items:
            parts.append("<ul>" + "".join(_item(it, doc_no, replaced) for it in sec.items) + "</ul>")
        else:
            parts.append(f"<p class='note'>{e(sec.note or '')}</p>")
    v = s.verification
    parts.append(f"<p class='meta'>Generato il {e(s.generated_at.strftime('%d/%m/%Y %H:%M'))} UTC · "
                 f"voci AI proposte {v.proposed}, verificate e mantenute {v.kept}</p></body></html>")
    # The model's name and version stay in the JSON metadata only (NFR-16): never in what users see.
    return "".join(parts)
