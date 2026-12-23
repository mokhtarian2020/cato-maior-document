# Cato Maior Document: instructions for Claude Code

**Start here:**
- [docs/PLAN.md](docs/PLAN.md): the design and the reasons for each choice.
- [docs/AGENT_HANDOFF.md](docs/AGENT_HANDOFF.md): current state and where to continue.
- [TASKS.md](TASKS.md): status (✅ done, 🔧 in progress, 📋 to do).

## What this service is

**Input:** 1 to 3 medical documents of one patient, 10 MB in total. Accepted formats: PDF (text or scanned), DOCX, TXT, CDA2 XML, JPEG/PNG.

**Output:** a draft Patient Summary (Profilo Sanitario Sintetico sections). Every item cites its document, page and verbatim quote.

**Flow:** asynchronous. The service answers `202` within 2 s and delivers the result later with a signed notification. Source documents are deleted when processing ends; the summary is deleted once delivered, or after 24 h at most.

**Spec:** *SRS Amir* v2, §4 and §5 (`~/Downloads/SRS Amir.docx`). Where the SRS says "LexiCare", it means this service.

**Status:** the extraction and summary pipeline works as a library and CLI (phases 2–4 of the plan).
The API, queue, delivery and storage (phases 1, 5, 6) are not built yet. See TASKS.md.

## Rules (always)

1. **Never modify LexiCare** (`/home/amir/Documents/Projects/LexiCare_new`).
   - Copied modules live in `src/cmdoc/lexicare/`, byte-identical except the edits listed in its `VENDORED.md`.
     Change behaviour in cmdoc's own code, not in the copy. `scripts/vendored_diff.sh` must show only those edits.
   - Copy the module's tests with it (`tests/lexicare/`).
2. **No real patient data** in git, test files, documentation, logs or error messages.
   - Tests use synthetic text only.
   - Real reports used for evaluation stay outside this folder.
3. **No cloud for patient data.** The AI model runs locally (Ollama).
4. **Secrets:**
   - never print or log a secret value; compare settings by key name only;
   - temporary files holding secrets are created with `umask 077` and deleted right after.
5. **Logs and errors** never contain clinical text, file names or codici fiscali. They hold only the request id and hashes.
6. **Clinical thresholds and normal ranges** come only from official sources (guidelines, scientific-society course books), each cited in the data file. No radiologist or clinician is available, so do not propose their review as the check.
7. **Uncited items are dropped.** A summary item without a quote that can be found on the cited page is never shown. Absence from the documents is written as "Non riportato nei documenti forniti", never as "assente".
8. **No AI model names** in text meant for users. The model name and version appear only in the result metadata (NFR-16).
9. **Ask the user first** before:
   - committing, pushing or deploying;
   - deleting data;
   - changing passwords or credentials;
   - making a fundamental change to the design.
10. **After every work session**, update `docs/AGENT_HANDOFF.md` and `TASKS.md`.

## Conventions

- **Stack:** Python 3.11, FastAPI, Pydantic v2, SQLAlchemy 2 + Alembic, PostgreSQL 16, Redis, Ollama.
- **Package name:** `cmdoc`, under `src/`, because the folder name has spaces.
- **Language:** code, comments and docs in English; messages for users (API errors, summary text) in Italian.
- **API:** contract first, `api/openapi.yaml` before code. Errors follow RFC 9457.
- **Tests:** pytest, run in a container with no network and throwaway keys. Every bug fix comes with a test.
- **Docs:** plain language, short sentences.

## Commands

```bash
docker build -f deploy/Dockerfile -t cmdoc:dev .        # image (python 3.11, tesseract ita, poppler)
scripts/test.sh                                          # all tests, in the image, no network
scripts/vendored_diff.sh                                 # copy vs LexiCare: only the documented edits
python -m cmdoc summarize a.pdf b.docx --cf XXX --html out.html [--no-ai]   # inside the image
python -m cmdoc summarize new.pdf --previous last.json --json updated.json   # update round (PLAN §1.1)
python -m cmdoc facts a.pdf                              # rule-based facts of one document
```

**Local AI:** container `cmdoc-ollama`, with its own volume `cmdoc_ollama`, holds `medgemma2:e4b` (the service's model since
22 Dec 2026), `qwen3:8b` (the way back), `alibayram/medgemma:latest` (comparison only) and `bge-m3`.
It sits on the internal network `cmdoc-internal`, which has no internet access. Run eval containers on that
network with `OLLAMA_HOST=http://cmdoc-ollama:11434`. LexiCare's Ollama is never used.

**Evaluation** (`eval/`, outputs to the scratchpad, never into this folder):
- `parity_dump.py` + `parity_compare.py`: LexiCare's code vs the copy vs the cmdoc pipeline on real reports;
  identifiers are kept as salted hashes only.
- `gold_eval.py`: known-answer test of the AI sections on the synthetic bundles.

## Layout

```
src/cmdoc/
  extract/     bytes → text per page (pdf, docx, txt, cda, image + OCR)
  lexicare/    LexiCare's extraction, copied (VENDORED.md)
  understand/  rule facts per document: labs, sizes, findings, vitals, doc type, pseudonymization, locate
  summarize/   sections, AI extraction + verifier, assembly, HTML
  pipeline.py, cli.py, models.py, config.py
tests/         unit tests (synthetic data only) + tests/lexicare (copied)
eval/          parity and gold-set scripts (no data)
deploy/        Dockerfile
```
Planned additions: `api/openapi.yaml`, `src/cmdoc/{api,deliver,store,jobs}/`, compose and nginx in `deploy/`.

`D1.RI.Report-SAL1.docx` in this folder is the user's note with the original request. It is not part of the service.
