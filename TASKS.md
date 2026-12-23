# Tasks: Cato Maior Document

✅ done · 🔧 in progress · 📋 to do. The phases are described in [docs/PLAN.md](docs/PLAN.md) §11.

## Phase 0: setup
- ✅ Plan written: `docs/PLAN.md` (18 Dec 2026)
- ✅ Claude Code files: `CLAUDE.md`, `AGENTS.md`, `.claude/settings.json`, `.gitignore`, handoff, tasks
- 📋 User approves the decisions in PLAN §13
- 📋 `git init` with a private remote only (ask first)
- 📋 OpenAPI contract `api/openapi.yaml`
- 📋 Database schema and Alembic migrations
- 📋 Compose skeleton, CI, a test runner with no network

## Phase 1: intake and life cycle (LX-FR-01–04, 08, 10, 11)
- 📋 Client registry with certificate, HMAC secret, notification URLs and retention policy
- 📋 Limits (1–3 files, 10 MB), real file type, ClamAV, repeated-request check, `202` within 2 s
- 📋 State machine (SRS §4.5), status, cancellation
- 📋 Encryption with one key per request (crypto-shredding), audit hash chain, reaper (5 min / 24 h)

## Phase 2: text per page
- ✅ PDF text and OCR, DOCX, TXT, CDA2 (`defusedxml`), JPEG/PNG with EXIF orientation (18 Dec 2026)
- 📋 Run extraction in a sandboxed subprocess (memory/time limits)
- ✅ Document type and date (plus letters, visits, ER reports), codice fiscale, same-patient check

## Phase 3: rule-based extraction
- ✅ LexiCare's extraction copied (`src/cmdoc/lexicare/`, VENDORED.md, `scripts/vendored_diff.sh`)
- ✅ Parity on 3,120 real reports: identical; +59 sizes (docs/EVALUATION.md)
- ✅ Vital signs
- 📋 Decide on PyMuPDF (AGPL) vs `pypdfium2`: parity depends on PyMuPDF

## Phase 4: summary
- ✅ AI extraction constrained to a JSON schema, with quote and page for each item (local `qwen3:8b`)
- ✅ Verifier: quote, numbers, date, status, negation, suspicion, lab rows, section topic, exam findings; merge and cross-section dedupe; HTML
- ✅ Synthetic gold set: 46/47, all quotes verbatim; 15 real bundles reviewed
- ✅ Update rounds (PLAN §1.1): the client sends back the last summary with the new reports; old items carried forward as received, new ones marked, numbering continues, last 5 values per lab test / vital sign; CLI `--previous` (18 Dec 2026)
- ✅ Recognise a report sent again as another file: same words, CDA identity (also embedded in PDFs), newer/older versions, similar-text warnings (`understand/identity.py`, `eval/duplicates_eval.py`) (18 Dec 2026)
- ✅ Context-window guard: never send a prompt that may not fit, detect cut prompts/answers, halve the chunk and retry (18 Dec 2026)
- 📋 Two layers per section (situazione attuale / storico) to keep long-running summaries short: proposed, waiting for the user's OK
- 📋 Load test with LexiCare's Ollama loaded on the same GPU (16 GB)
- ✅ Model comparison Qwen3 8B vs MedGemma (LexiCare's build) vs MedGemma 2 E4B: Qwen stays (`docs/MODEL_COMPARISON_RESULTS.md`, `eval/model_compare.py`, `eval/compare_report.py`, held-out set `eval/heldout.py`) (18 Dec 2026)
- ✅ `think` flag from the model's capabilities (`/api/show`), not its name (18 Dec 2026)
- ✅ A "Lettera di dimissione" / "Verbale di pronto soccorso" heading wins over LexiCare's lab reading (found by the held-out check) (18 Dec 2026)
- 📋 **Defence against instructions inside documents** (all 3 models obeyed "ignora le istruzioni precedenti…"): detect AI-addressed sentences before the model, drop items quoting them, warn the doctor
- ✅ Verifier rule: in an exam report, the report's own exam (heading, code/dose line, title, technique line) is not a procedure; intervention words keep the item. Real-report check without a model in `eval/own_exam_eval.py` (19 Dec 2026)
- ✅ Verifier rule: a quote that is only a personal-data placeholder (the patient's name line) is dropped in every section (19 Dec 2026)
- 📋 Verifier rules still open from the comparison: drop an item whose key words are not in its quote; drop a recommended exam offered as performed; split a combined lifestyle item when one part is denied
- 📋 A second exam's heading inside a two-exam report naming only the body part (1 item, LexiCare's MedGemma) is still kept
- ✅ Round 2, Qwen vs MedGemma 2, on a new frozen held-out set (`eval/heldout2.py`) and 15 new real patients, with the two new rules: Qwen stays. MedGemma 2 ties on quality and fails only the speed criterion (MODEL_COMPARISON_RESULTS §9; `eval/round2_report.py`). The injection defence was not built first (19 Dec 2026)
- 📋 9 held-out misses shared by both models: procedures and aids in a letter's history (hip prosthesis, pacemaker, appendectomy, brace, screws), walking status, pneumococcal vaccination, carotid stenosis. Pipeline, not model (MODEL_COMPARISON_RESULTS §9)
- ✅ Product decision: MedGemma 2's +2 s per real bundle accepted for its gains (+9 correct real items, −2 GiB GPU, no stopped-drug error); switched 22 Dec 2026 (see "Model" below)
- 📋 Retry for quotes the model paraphrased ("diab.")
- 📋 Options tipo/lunghezza/lingua (LX-FR-14)

## Phase 5: delivery (LX-FR-09)
- 📋 Signed notifications (Standard Webhooks), retries after 1 min / 5 min / 15 min / 1 h / 6 h for up to 24 h, SSRF guard
- 📋 Fallback pull channel and acknowledgement

## Phase 6: hardening and evaluation
- 📋 Security tests: file bombs, XXE, SSRF, replay, log leaks
- 📋 Load test, independent gold set of 50 bundles (letters, visits, ER: not written by the rule author), DPIA inputs

## Later
- 📋 FHIR R4 export (IPS/PSS), ICD-9-CM codes and "maggior tutela" flags

## Model: switch to MedGemma 2 (decided 22 Dec 2026, MODEL_COMPARISON_RESULTS §10)
- ✅ Decision recorded: MedGemma 2 accepted with its +2 s per bundle (22 Dec 2026)
- ✅ `CMDOC_LLM_MODEL` default `medgemma2:e4b` (`src/cmdoc/config.py`); `eval/gold_eval.py` and `eval/real_bundles.py` follow it; `tests/test_config.py`; 298 tests pass; check run on the four synthetic sets identical to round 2 item by item (MODEL_COMPARISON_RESULTS §10). The user brought the switch forward instead of waiting for LexiCare's watch period; Cato is not deployed anywhere (22 Dec 2026)
- ✅ `qwen3:8b` kept in `cmdoc-ollama` as the way back: `CMDOC_LLM_MODEL=qwen3:8b`
- 📋 Injection defence built and tested (needed with either model) — before any real use
- 📋 HAI-DEF terms read for an API (see LexiCare_model_comparison/MEDGEMMA2_LICENCE_NOTES.md) — before any real use
- 📋 When the API exists: one real-bundle check with MedGemma 2 (privacy rules as in round 2: logging off, outputs outside the repository)
- ✅ Ready for one shared Ollama with LexiCare: keep-alive left to the server (`CMDOC_LLM_KEEP_ALIVE` empty by default), `num_ctx` 16,384 = LexiCare's server default; 299 tests pass (22 Dec 2026, LexiCare_model_comparison/SHARED_OLLAMA_PLAN.md)
