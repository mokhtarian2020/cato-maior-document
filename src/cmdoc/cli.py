"""Command line, for local runs and evaluation:

    python -m cmdoc summarize a.pdf b.docx [--cf CF] [--no-ai] [--json out.json] [--html out.html]
    python -m cmdoc summarize new.pdf --previous last.json --json updated.json   # update round
    python -m cmdoc facts a.pdf            # the rule-based facts of one document, as JSON
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .extract import DocumentError, extract
from .pipeline import summarize
from .summarize.llm import OllamaLLM
from .summarize.render import render_html
from .understand import understand


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cmdoc")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("summarize")
    s.add_argument("files", nargs="+", type=Path)
    s.add_argument("--cf", help="codice fiscale del paziente (controllo stesso paziente)")
    s.add_argument("--no-ai", action="store_true")
    s.add_argument("--model")
    s.add_argument("--previous", type=Path, help="ultima sintesi JSON inviata al cliente (aggiornamento)")
    s.add_argument("--json", type=Path)
    s.add_argument("--html", type=Path)
    f = sub.add_parser("facts")
    f.add_argument("file", type=Path)
    a = p.parse_args(argv)

    try:
        if a.cmd == "facts":
            facts = understand(extract(a.file.read_bytes()))
            out = {"title": facts.title, "category": facts.category, "date": facts.date,
                   "pages": len(facts.doc.pages), "ocr_pages": facts.doc.ocr_pages,
                   "facts": [{"kind": x.kind, "text": x.text, "locator": x.location.locator if x.location else None,
                              **x.details} for x in facts.facts]}
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0
        llm = None if a.no_ai else OllamaLLM(model=a.model)
        summary = summarize([(x.name, x.read_bytes()) for x in a.files], patient_cf=a.cf, llm=llm,
                            previous_summary=a.previous.read_bytes() if a.previous else None)
    except DocumentError as e:
        print(f"Richiesta rifiutata: {e}", file=sys.stderr)
        return 2
    if a.json:
        a.json.write_text(summary.model_dump_json(indent=2), encoding="utf-8")
    if a.html:
        a.html.write_text(render_html(summary), encoding="utf-8")
    if not a.json and not a.html:
        print(summary.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
