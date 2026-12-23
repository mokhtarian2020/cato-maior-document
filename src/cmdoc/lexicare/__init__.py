"""LexiCare's extraction modules, copied (see VENDORED.md for the source and the exact edits).

One behaviour is switched off here rather than edited in the copy:

SRS LX-FR-13 — nothing reaches an AI model before pseudonymization. LexiCare's last-resort exam-title
guess (pdf_parser._infer_title_with_ai) sends the first 60 lines of the raw report, with the patient's
name and codice fiscale, to the model. It is reached by 49 of 3,120 real reports (1.6 %, eval/parity);
there the title stays what the rules found, and the document-type rules (understand/doc_type.py) apply.
"""

from . import pdf_parser as _pdf_parser


def _no_ai_title(text: str) -> None:
    return None


_pdf_parser._infer_title_with_ai = _no_ai_title
