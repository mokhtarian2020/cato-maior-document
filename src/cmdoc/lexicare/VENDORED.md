# Copied LexiCare code

Source: `LexiCare_new/backend/core/` (working tree of 18/12/2026, on top of commit `26b2e59`).
LexiCare itself is never modified. `scripts/vendored_diff.sh` prints the current differences between
LexiCare and this copy. It should show only the edits below. Anything else means LexiCare changed
after the copy, and someone has to decide whether to re-copy.

## Files

| Copy | Original | Edited |
|---|---|---|
| `pdf_parser.py` | `core/pdf_parser.py` | yes (1) |
| `grounding.py` | `core/grounding.py` | yes (2) |
| `rag_context.py` | `core/rag_context.py` | yes (2) |
| `icd10_client.py` | `core/icd10_client.py` | yes (2) |
| `report_segmenter.py`, `clinical_values.py`, `imaging_references.py`, `finding_classifier.py`, `anonymizer.py`, `ner_pipeline.py`, `loinc_mapper.py` | same names in `core/` | no |
| `data/imaging_references.json`, `data/finding_classifier.npz` | `core/data/` | no (byte-identical) |
| `../data/loinc_neuromed_subset.json` | `backend/data/` | no (byte-identical) |

## Edits

1. `pdf_parser.extract_metadata(file_bytes, text=None)`. With `text`, the PDF reading is skipped (`doc = None`), so DOCX, TXT, CDA and image documents go through the same extraction. A PDF passes `text=None` and runs exactly as in LexiCare.
2. Import lines only. LexiCare's `try: from core… except ImportError: from backend.core…` shims become relative imports (`from . import …`), including the two imports inside functions (`grounding.lab_findings`, `icd10_client`).

## Behaviour switched off

`__init__.py` replaces `pdf_parser._infer_title_with_ai` with a function that returns `None`. That function is LexiCare's last-resort title guess: it sends 60 raw lines, including the patient's name and codice fiscale, to the AI model. That conflicts with SRS LX-FR-13 (pseudonymize before the AI). It is reached by 49 of 3,120 real reports.

## Network use of the copied code

- `finding_classifier` embeds the report's sentences with `bge-m3` through Ollama (`OLLAMA_HOST` = cmdoc's own Ollama, same model digest as LexiCare's: `790764642607`). The sentences are LexiCare's de-identified text (codice fiscale and patient name removed). If the service is down, the classifier is skipped and the rules alone list the findings, as in LexiCare.
- `icd10_client` HTTP calls are never made by cmdoc: only `is_normal_finding`, a local function, is imported.

## Verified

`eval/parity_dump.py` runs the same calls on LexiCare's original code and on this copy, over 3,116 real radiology reports and 4 laboratory reports: the output is identical on every field. The tests copied in `tests/lexicare/` pass, except 3 that need LexiCare's comparator, which is not copied.
