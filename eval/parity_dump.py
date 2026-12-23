"""Extraction parity: the same PDFs through LexiCare's own code and through cmdoc.

    --impl lexicare   LexiCare's backend/core (mounted read-only at --lexicare), the calls of its upload flow
    --impl vendored   the same calls on cmdoc's copy (cmdoc.lexicare): must give identical results
    --impl pipeline   cmdoc's own pipeline (extract → understand): differences are by design and are reviewed

Writes one JSON line per PDF. Identifiers (codice fiscale, name, birth date) are kept only as salted hashes
(CMDOC_EVAL_SALT), so the output can be compared without containing them. Run with no network.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import sys
from multiprocessing import Pool
from pathlib import Path

_SALT = os.environ.get("CMDOC_EVAL_SALT", "").encode()
_MODS: dict = {}


def _h(value) -> str | None:
    if not value:
        return None
    return hmac.new(_SALT, str(value).strip().upper().encode(), hashlib.sha256).hexdigest()[:16]


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()[:16]


class _Count(logging.Handler):
    def __init__(self):
        super().__init__()
        self.ai_title = 0

    def emit(self, record):
        if "AI title" in record.getMessage() or "AI inferred exam title" in record.getMessage():
            self.ai_title += 1


def _init(impl: str, lexicare: str):
    logging.basicConfig(level=logging.CRITICAL)
    if impl == "lexicare":
        sys.path.insert(0, lexicare)
        from core import grounding, pdf_parser, rag_context            # noqa: E402
    else:
        from cmdoc.lexicare import grounding, pdf_parser, rag_context  # noqa: E402
    _MODS.update(pdf_parser=pdf_parser, grounding=grounding, rag_context=rag_context, impl=impl)
    counter = _Count()
    logging.getLogger().addHandler(counter)
    logging.getLogger().setLevel(logging.INFO)
    for name in list(logging.root.manager.loggerDict):
        logging.getLogger(name).setLevel(logging.INFO)
    _MODS["counter"] = counter


def _labs(values) -> dict:
    out = {}
    for k, v in (values or {}).items():
        if isinstance(v, dict):
            out[k] = [str(v.get("value")), str(v.get("unit") or ""), str(v.get("reference") or ""), v.get("abnormal")]
        else:
            out[k] = [str(v)]
    return out


def _measures(ms) -> list:
    return [[m.get("label"), round(float(m["mm"]), 2), m.get("side"), bool(m.get("lesion"))] for m in ms]


def _lexicare_calls(data: bytes) -> dict:
    """The upload flow of LexiCare (api/analyze.py): metadata, then the findings list of pipeline v2."""
    pp, gr, rc = _MODS["pdf_parser"], _MODS["grounding"], _MODS["rag_context"]
    meta = pp.extract_metadata(data)
    text = meta.get("full_text") or ""
    prepared = rc.prepare_report_text(text, meta.get("patient_name"))
    if meta.get("report_category") == "laboratory":
        findings = gr.lab_findings(text, meta.get("laboratory_values") or {})[0]
    else:
        findings = gr.ground_findings([], prepared)[0]
    return {
        "text_sha": _sha(text), "chars": len(text),
        "title": meta.get("report_type"), "category": meta.get("report_category"), "date": meta.get("report_date"),
        "cf": _h(meta.get("codice_fiscale")), "name": _h(meta.get("patient_name")), "birth": _h(meta.get("birth_date")),
        "labs": _labs(meta.get("laboratory_values")),
        "text_findings": _sha(json.dumps(meta.get("text_findings"), sort_keys=True, default=str)),
        "dates": _sha(json.dumps(meta.get("extracted_dates"), sort_keys=True, default=str)),
        "findings": findings,
        "measures": _measures(rc._measured_sentences(text, meta.get("report_type") or "")),
    }


def _pipeline(data: bytes) -> dict:
    from cmdoc.extract import extract
    from cmdoc.understand import understand
    doc = extract(data)
    f = understand(doc)
    facts = f.facts
    lab_names = [x.text.split(":")[0] for x in facts if x.kind == "lab"]
    return {
        "text_sha": _sha(doc.text), "chars": len(doc.text), "pages": len(doc.pages), "ocr_pages": len(doc.ocr_pages),
        "title": f.title, "category": f.category, "date": f.date,
        "cf": _h(f.codice_fiscale), "name": _h(f.patient_name),
        "labs": _labs(f.lexicare.get("laboratory_values")), "lab_facts": lab_names,
        # a laboratory report's "findings" in LexiCare are its abnormal values (grounding.lab_findings)
        "findings": [x.text for x in facts if x.kind == "finding" or (
            f.category == "laboratory" and x.kind == "lab" and x.details.get("fuori_riferimento") == "sì")],
        "measures": [[x.text, float(x.details["misura_mm"]), x.details.get("lato"), None]
                     for x in facts if x.kind == "measure"],
        "measure_refs": [x.details.get("esito") for x in facts if x.kind == "measure" and "esito" in x.details],
        "vitals": [x.text for x in facts if x.kind == "vital"],
        "facts": len(facts), "located": sum(1 for x in facts if x.location is not None),
        "located_page": sum(1 for x in facts if x.location is not None and x.location.page is not None),
    }


def _one(path: str) -> dict:
    data = Path(path).read_bytes()
    counter = _MODS["counter"]
    counter.ai_title = 0
    rec = {"id": hashlib.sha256(data).hexdigest()[:16]}
    try:
        rec.update(_pipeline(data) if _MODS["impl"] == "pipeline" else _lexicare_calls(data))
    except Exception as exc:                       # noqa: BLE001 — recorded, compared like any other result
        rec["error"] = type(exc).__name__
    rec["ai_title"] = counter.ai_title
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--impl", choices=["lexicare", "vendored", "pipeline"], required=True)
    ap.add_argument("--lexicare", default="/lexicare")
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("inputs", nargs="+")
    a = ap.parse_args()
    if not _SALT:
        sys.exit("CMDOC_EVAL_SALT is required")
    paths = sorted(str(p) for d in a.inputs for p in Path(d).glob("*.pdf"))
    with Pool(a.workers, initializer=_init, initargs=(a.impl, a.lexicare)) as pool, open(a.out, "w") as out:
        for i, rec in enumerate(pool.imap(_one, paths, chunksize=8), 1):
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if i % 500 == 0:
                print(f"{a.impl}: {i}/{len(paths)}", file=sys.stderr, flush=True)
    print(f"{a.impl}: {len(paths)} documents → {a.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
