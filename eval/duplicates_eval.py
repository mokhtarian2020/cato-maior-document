"""Duplicate detection (understand/identity.py) on real reports. Prints counts only: no file name,
no text, no identifier (patients are grouped by a salted HMAC made per run and never printed).

1. Every report is added to its patient's summary in date order, as update rounds would: what does
   compare() decide, and do the warnings fall on versions of one report (CDA setId) or on others?
2. 300 sampled reports come back as another file: re-saved PDF, DOCX of the same lines, re-typeset
   PDF with a print stamp and page numbers, and (60) a scan read with OCR.

    python -I eval/duplicates_eval.py /data/storage [--workers 6] [--sample 300] [--scans 60]
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import hmac
import io
import os
import random
import sys
from collections import Counter, defaultdict
from multiprocessing import Pool

sys.path.insert(0, "/app/src")
import logging  # noqa: E402

logging.disable(logging.WARNING)

SALT = os.urandom(32)


def _info(data: bytes, doc_id: str = "D1"):
    from cmdoc.extract import extract
    from cmdoc.models import DocumentInfo
    from cmdoc.understand import _metadata
    from cmdoc.understand.identity import document_identity
    doc = extract(data, document_id=doc_id)
    meta = _metadata(doc)
    info = DocumentInfo(document_id=doc_id, sha256=doc.sha256, size_bytes=doc.size, format=doc.format,
                        pages=len(doc.pages), title=meta.get("report_type"), date=meta.get("report_date"),
                        patient_check="corrisponde", identity=document_identity(doc))
    return info, doc, meta.get("codice_fiscale")


def _one(path: str):
    info, _doc, cf = _info(open(path, "rb").read())
    return (hmac.new(SALT, cf.encode(), "sha256").hexdigest() if cf else None), info.model_dump_json()


def _date_key(d):
    from cmdoc.summarize.assemble import _date_key as dk
    v = dk(d)
    return (v is None, v.toordinal() if v else 0)


def _copies(args):
    path, scan = args
    import docx
    import fitz
    from cmdoc.understand.identity import compare
    data = open(path, "rb").read()
    orig, doc, _ = _info(data)
    lines = [ln for p in doc.pages for ln in p.text.splitlines()]
    out = {}
    c = fitz.open(stream=data, filetype="pdf")
    c.set_metadata({"producer": "altro sistema", "title": "copia"})
    variants = {"resave": c.tobytes(garbage=4, deflate=True)}
    d = docx.Document()
    for ln in lines:
        d.add_paragraph(ln)
    b = io.BytesIO()
    d.save(b)
    variants["docx"] = b.getvalue()
    a = fitz.open()
    per = 25
    chunks = [lines[i:i + per] for i in range(0, len(lines), per)] or [[]]
    for n, chunk in enumerate(chunks, 1):
        pg = a.new_page(width=595, height=842)
        head = ["Copia conforme all'originale - stampata il 18/12/2026 10:32"] if n == 1 else []
        pg.insert_textbox(fitz.Rect(36, 36, 559, 790), "\n".join(head + chunk), fontsize=7.5, fontname="cour")
        pg.insert_text((36, 815), f"Pagina {n} di {len(chunks)}", fontsize=7)
    variants["retypeset"] = a.tobytes()
    if scan:
        s = fitz.open()
        for page in fitz.open(stream=data, filetype="pdf"):
            pix = page.get_pixmap(dpi=200)
            sp = s.new_page(width=page.rect.width, height=page.rect.height)
            sp.insert_image(sp.rect, stream=pix.tobytes("png"))
        variants["scan_ocr"] = s.tobytes()
    for name, v in variants.items():
        info, _d, _ = _info(v, "D2")
        out[name] = compare(info, [orig]).action
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--sample", type=int, default=300)
    ap.add_argument("--scans", type=int, default=60)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    from cmdoc.models import DocumentInfo
    from cmdoc.understand.identity import compare

    paths = sorted(p for d in a.dirs for p in glob.glob(os.path.join(d, "*.pdf")))
    with Pool(a.workers) as pool:
        recs = pool.map(_one, paths, chunksize=8)
    by_patient = defaultdict(list)
    for cf, js in recs:
        by_patient[cf or os.urandom(8).hex()].append(DocumentInfo.model_validate_json(js))
    actions, similar_kind = Counter(), Counter()
    for docs in by_patient.values():
        docs.sort(key=lambda d: (_date_key(d.date), d.identity.cda_version or 0))
        known = []
        for i, d in enumerate(docs):
            d = d.model_copy(update={"document_id": f"D{i + 1}"})
            m = compare(d, known)
            actions[m.action] += 1
            if m.action == "similar":
                o = known[m.other].identity
                kind = ("same CDA series" if d.identity.cda_set and d.identity.cda_set == o.cda_set
                        else "one side without CDA" if not (d.identity.cda_set and o.cda_set) else "other")
                same_title = (d.title or "").lower() == (known[m.other].title or "").lower()
                similar_kind[f"{kind}, {'same' if same_title else 'other'} title"] += 1
            if m.action == "skip_text":
                continue
            if m.action == "replaces":
                known[m.other].replaced_by = d.document_id
            elif m.action == "older":
                d.replaced_by = known[m.other].document_id
            known.append(d)
    print(f"reports: {len(recs)}  patients: {len(by_patient)}  with CDA identity: "
          f"{sum(1 for docs in by_patient.values() for d in docs if d.identity.cda_set)}")
    print("1. all reports added in date order:", dict(actions))
    print("   warnings 'similar text' by kind:", dict(similar_kind))

    random.seed(a.seed)
    sample = random.sample(paths, min(a.sample, len(paths)))
    with Pool(a.workers) as pool:
        res = pool.map(_copies, [(p, i < a.scans) for i, p in enumerate(sample)], chunksize=2)
    print("2. the same report as another file (expected: skip, or at least a warning):")
    for name in ("resave", "docx", "retypeset", "scan_ocr"):
        c = Counter(r[name] for r in res if name in r)
        print(f"   {name:10s} n={sum(c.values())}", dict(c))


if __name__ == "__main__":
    main()
