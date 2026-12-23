# Agent handoff: Cato Maior Document

The current state, for the next session. Update it at the end of every session.

## State (22 Dec 2026)

- **Phase:** the pipeline works as a library and CLI: phases 2–4 of PLAN §11. Phases 1, 5 and 6 are not built: API, queue, delivery, encryption, ClamAV.
  - The folder is not a git repository yet. `git init` waits for the user's OK.
- **Design:** [PLAN.md](PLAN.md), version 0.2. The user has not formally approved PLAN §13 items 1–5. Item 6 (updates) is decided.
- **Update rounds (PLAN §1.1), built:** the client stores the summary and sends it back with the next reports. The user decided that what comes back is trusted as it is, edited by the doctor or not: no seals, no edit tracking.
  - Code: `summarize/previous.py` (validate, numbering, known hashes), `assemble._join_previous` and `_last_values`, `pipeline.summarize(previous_summary=…)`, CLI `--previous`.
  - Schema 1.1: `Item.new`, `Item.origin = "esterno"` (client-added items), `Item.sources` may be empty, `PatientSummary.sequence`, `DocumentInfo.identity` and `replaced_by`.
  - Same report as another file: `understand/identity.py` (rules in its docstring and PLAN §1.1). The CDA identity is read also from the CDA embedded in PDFs (`extract/pdf.py: pdf_identity`) without touching the page text, so parity with LexiCare holds.
- **Quality:** [EVALUATION.md](EVALUATION.md). In short:
  - extraction identical to LexiCare on 3,120 real reports, plus 59 sizes LexiCare misses;
  - AI sections 46/47 on the synthetic set, with every item quoted verbatim;
  - the verifier catches the AI's inventions on real reports (22 of 83 proposals).
- **Tests:** `scripts/test.sh`: 299 passed, 3 skipped (LexiCare comparator, not copied) (22 Dec 2026).
- **Local AI:** container `cmdoc-ollama` (volume `cmdoc_ollama`: `medgemma2:e4b` in use since 22 Dec 2026; `qwen3:8b` kept as the way back; `alibayram/medgemma:latest` kept from the comparison; `bge-m3`), on the network `cmdoc-internal`, which has no internet.
  - **22 Dec 2026: switched to MedGemma 2 (`medgemma2:e4b`, version `a08adf230cf2`).** The user accepted its slower speed (+2 s per bundle) for its fewer errors, less GPU and one model shared with LexiCare, then asked to switch at once instead of waiting for LexiCare's watch period. `CMDOC_LLM_MODEL` defaults to `medgemma2:e4b`; way back: `CMDOC_LLM_MODEL=qwen3:8b`. The injection defence and the HAI-DEF read are still needed before any real use. Record and check run: [MODEL_COMPARISON_RESULTS.md](MODEL_COMPARISON_RESULTS.md) §10.
  - **Model comparison done (18 Dec 2026), round 2 done (19 Dec 2026):** Qwen3 8B stays both times. Results in [MODEL_COMPARISON_RESULTS.md](MODEL_COMPARISON_RESULTS.md) (§9 for round 2). In round 2 MedGemma 2 tied on quality and failed only the speed criterion. Models obey an instruction planted in a report: the defence is the first open item in TASKS.
  - Started with `--restart unless-stopped`. Stop it with `docker stop cmdoc-ollama`.
  - LexiCare's Ollama is not used.
- **Claude Code files in place:** `CLAUDE.md`, `AGENTS.md`, `.claude/settings.json`, `.gitignore`, this file, `TASKS.md`.
  - `.claude/settings.json` blocks reading `.env` and key files, and blocks editing anything in LexiCare.

## Inputs and what we found in them

- **SRS:** `~/Downloads/SRS Amir.docx`, titled "SRS – Servizio Valutazione Dolore da Volto e Sintesi Referti (v2)".
  - It has only §4 (this service) and §5 (the NFRs). The AI Pain Detect sections are missing; only its diagram is there.
  - NFR-04, 12, 13, 14 and 17 have no text. PLAN §8 proposes values for them, to be confirmed.
  - NFR-05 allows an AI provider in the EU, but the user's rule is **no cloud**, so the model runs locally.
- **Summary format:** the Mediatec FAQ, *Quali sono i dati che vengono inviati con il Patient Summary*.
  - It lists the mandatory and optional sections but gives no codes.
  - Its rule: when allergies or family history are not recorded, the summary must say they are *not known*.
- **Section codes:** HL7 Italia, *CDA to FHIR – PSS* (`cda2fhirPs`, draft 0.1.0).
  - The LOINC codes in PLAN §3 come from there.
  - It gives no cardinalities, so check those against the HL7 Italia PSS guide before the FHIR export.
- **LexiCare modules to copy:** listed in PLAN §9. Most have no internal dependencies. The exceptions:
  - `grounding.py` imports `icd10_client`, `finding_classifier`, `pdf_parser` and `rag_context`;
  - `pdf_parser.py` imports `ollama` for the title fallback;
  - `job_queue.py` depends on LexiCare's database models.
- **Licence:** LexiCare's PDF library, PyMuPDF (`fitz`), is AGPL-3.0. PLAN §13 recommends `pypdfium2` for this service.

## Decisions waiting for the user (PLAN §13)

1. Output format: JSON and HTML now, FHIR later.
2. Local model: decided 22 Dec 2026, MedGemma 2 (MODEL_COMPARISON_RESULTS.md §10). Still open: the legal read of the HAI-DEF terms for an API.
3. `pypdfium2` instead of PyMuPDF.
4. The caller sends the codice fiscale, used only for the same-patient check and then stored only as an HMAC.
5. The stand-alone variant stays out of v1.

## How the code is organised

- `extract/`: bytes to pages, for PDF (PyMuPDF + OCR), DOCX, TXT, CDA (`defusedxml`) and images (EXIF orientation + OCR).
- `lexicare/`: LexiCare's modules, copied. See `VENDORED.md`. `scripts/vendored_diff.sh` must show only the 4 documented edits.
  - `__init__.py` switches off LexiCare's AI title guess, which sends raw text to the model.
- `understand/`: per document, LexiCare's metadata + lab values (abnormal marks from `grounding.lab_findings`) + sizes (paragraph split) + findings (LexiCare's exact call) + vitals.
  - It also holds the document-type rules for letters and visits, the same-patient check, pseudonymization, and `locate` / `locate_part` for verbatim quotes.
- `summarize/`: AI extraction in 2 section groups per chunk; the verifier (every rule has a test in `tests/test_summary.py`); assembly with merge and cross-section dedupe; HTML.

## Known limits

- A scan of a report already in the summary is often only warned about, not skipped (OCR text is never identical). By design: text similarity never skips.
- The GPU (16 GB) is shared with LexiCare's Ollama; the two servers do not coordinate memory. Measure in the load test (EVALUATION §6).
- PyMuPDF is AGPL-3.0 (PLAN §13 proposed `pypdfium2`). Parity with LexiCare depends on PyMuPDF, because LexiCare's parser is built on it. Decision for the user.
- No real scanned report was available: OCR is tested on synthetic images only.
- The real corpus is radiology. Discharge letters, visits and emergency-room reports are tested on synthetic documents only. An independent gold set of about 50 bundles is still needed (phase 6).
- Family history is lost when the model abbreviates inside its quote ("diab."). A retry that asks the model to re-copy failed quotes could recover it. Not built.

## Where to continue

1. Build the defence against instructions inside documents (not approved yet) and the open verifier rules (lifestyle split first: it is the one safety defect both models share). Then look at the 9 held-out misses both models share (TASKS, phase 4). Round 2 is done: Qwen stays (MODEL_COMPARISON_RESULTS §9).
1. Ask the user to approve PLAN §13, plus the PyMuPDF licence question.
2. Phase 1: OpenAPI contract, intake, limits, state machine, crypto-shredding.
3. Phase 6: an independent gold set (synthetic letters and visits written by someone other than the rule author).

## Session log

- **18 Dec 2026:** read the SRS, the Mediatec page and the HL7 Italia map, and checked which LexiCare modules can be reused. Wrote PLAN.md and the Claude Code files.
- **18 Dec 2026 (later):** built phases 2–4 and copied LexiCare's extraction.
  - Ran the parity test on 3,120 real reports.
  - Set up the local AI, ran the synthetic gold set and 15 real bundles.
  - Fixed every failure mode the runs showed. See EVALUATION.md.
- **18 Dec 2026 (evening):** the user asked for update rounds: the client sends back the last summary with the new reports. Built PLAN §1.1 with tests. 3 rounds with the local AI give the same 37 items as one request (EVALUATION §4).
  - The user also asked how PyMuPDF and `pypdfium2` differ; the licence decision is still open.
- **18 Dec 2026 (latest):** the user asked why not MedGemma. Checked: MedGemma 2 E4B is in Ollama's official library (`medgemma2:e4b`, 6.6 GB, Q4_K_M, 7.5B in total, HAI-DEF licence). Wrote `docs/MODEL_COMPARISON.md` (fairness rules, test sets, metrics, decision rule fixed in advance). Not run yet.
- **18 Dec 2026 (late night):** the user asked about Ollama's context limits and the latest news. Measured tokens per call (max 5,820 of 16,384), showed on 0.32.6 that an over-long prompt is cut silently, and built the guard (EVALUATION §6). Also researched how to keep summaries short (IPS, eHN Release 3.4, AORTIS, problem-oriented view): a two-layer design (situazione attuale / storico) is proposed, waiting for the user's OK.
- **18 Dec 2026 (night):** the user asked for the best fix for "same report sent again as another file". Measured on the real reports first (67% embed a CDA; text similarity cannot separate copies from different reports), then built `understand/identity.py`: only identical content is dropped, everything else is kept and labelled. Results in EVALUATION §5.
- **18 Dec 2026 (night, model comparison):** the user asked to compare Qwen3 8B, the MedGemma build LexiCare runs and MedGemma 2 E4B, without questions, results in a file. Pulled `medgemma2:e4b` (network on, then off); copied `alibayram/medgemma:latest` from LexiCare's Ollama (read-only there, blobs checked by SHA-256). Made the `think` flag capability-based. Wrote and froze the held-out set `eval/heldout.py` (12 documents, 101 expected items, SHA-256 in MODEL_COMPARISON.md §8); its structural check found and fixed a doc-type bug (discharge letter read as a lab report). Ran `eval/model_compare.py` (6 passes, 38 min, deterministic), did a blinded review of 140 real items, wrote `docs/MODEL_COMPARISON_RESULTS.md`. Qwen stays; MedGemma 2 is the challenger after two pipeline fixes; LexiCare's MedGemma was the weakest. Raw outputs in the session scratchpad only.
- **19 Dec 2026:** added MODEL_COMPARISON_RESULTS §8: per-bundle intervals and LexiCare's comparison of the same models (MedGemma 2 won there). Verdict here unchanged, Qwen stays. MedGemma 2's whole precision gap on real reports is the exam-heading error. The re-run needs a new held-out set.
- **19 Dec 2026 (later):** the user asked for the best fix for MedGemma 2's exam-heading error. Built two verifier rules with tests (`tests/test_own_exam.py`): the report's own exam is not a procedure, and a placeholder-only quote is dropped. The second came from checking the rule's misses: 6 kept items (MedGemma 2: 2, LexiCare's MedGemma: 4, Qwen: 0) quoted only the patient's name, which the masked review sheet had hidden. Checked with no model by `eval/own_exam_eval.py` on LexiCare's 3,116 real reports (read-only): replay of the comparison's real items, and a sweep of every line and sentence, split dev/test. Results in MODEL_COMPARISON_RESULTS §8. Prompts unchanged.
- **19 Dec 2026 (afternoon, round 2):**
  - **Request and plan:** the user approved a new Qwen vs MedGemma 2 run on new data, on the shared GPU. The rule was frozen first (MODEL_COMPARISON §9): new held-out set `eval/heldout2.py` (4 patients, 12 documents, 6 of them radiology, 84 items, SHA-256 recorded), and 15 new real patients (seed 8, round 1's excluded).
  - **Code:** the runner gained source flags in the review sheet (exam report, heading line, personal data, quote not found). New report script: `eval/round2_report.py`.
  - **Run:** 4 passes, deterministic. Blinded review of 100 items; labels hashed before unblinding.
  - **Result:** Qwen stays. Recall −1.2 points [−8.3, +6.0]; precision −1.2 [−14.4, +8.7]; MedGemma 2 has 0 wrong items (12 in round 1), +9 correct [+1, +18], 0 vs 2 safety errors (Qwen listed stopped tamoxifen as current), 5.3 vs 7.3 GiB GPU, but a median of 7.9 vs 5.8 s per real bundle (+36%, limit +10%).
  - **Rule check:** a trace re-run read the 9 items the new rules dropped: all the report's own exam, no true procedure lost.
  - **Privacy incident:** that trace script lacked `logging.disable`, and the vendored PDF parser printed one real patient's name, birth date and tax code into the session's tool output. The scratch file was cleaned, and the user was told. **Any script that runs the parser on real reports must disable logging first** (`eval/model_compare.py` already does).
  - **Not done:** the injection defence was not built and was not part of the approval.
- **22 Dec 2026 (switch to MedGemma 2):** the user asked to set Cato to MedGemma 2 too, right after LexiCare went live on it.
  - **Code:** `src/cmdoc/config.py` default `medgemma2:e4b`; `eval/gold_eval.py` and `eval/real_bundles.py` take their default model from the config; new `tests/test_config.py` (default and way back). Nothing else needed: `summarize/llm.py` already sends `think=False` to models that declare thinking, and the copied parser's AI title guess is switched off in `cmdoc/lexicare/__init__.py`.
  - **Checks:** 298 tests pass. `eval/model_compare.py` with MedGemma 2 on the four synthetic sets (no real data): every bundle identical to round 2, 70/70 valid JSON. Results in MODEL_COMPARISON_RESULTS §10. Raw file in the session scratchpad only.
  - **Docs:** CLAUDE.md (models held), EVALUATION.md (which model measured what), TASKS, MODEL_COMPARISON_RESULTS §10, this file. Pre-edit copies of the changed files are in the session scratchpad (no git repository here).
  - **Not done:** injection defence, HAI-DEF read, a real-bundle check (needs the API). Nothing deployed: Cato has no deployment.
- **22 Dec 2026 (one Ollama setup for both apps):** the user asked to keep the model loaded and to fix one context length, for the day Cato and LexiCare share one Ollama (LexiCare_model_comparison/SHARED_OLLAMA_PLAN.md).
  - **Code:** `CMDOC_LLM_KEEP_ALIVE` is empty by default and `summarize/llm.py` sends `keep_alive` only when it is set, so the server's `OLLAMA_KEEP_ALIVE` decides (shared server: -1, always loaded; this machine's `cmdoc-ollama` keeps its 2 min). `num_ctx` stays 16,384, the same value LexiCare's Ollama configuration now sets as its default (on disk there, not live yet), so the two apps' requests never force a reload. Test: `tests/test_llm.py::test_keep_alive_is_sent_only_when_set`; 299 tests pass.
  - **Checked** on a test Ollama with `OLLAMA_CONTEXT_LENGTH=16384`: requests without `num_ctx` (LexiCare) and with 16,384 (Cato) alternate with no reload (0.3 s); 4,096 still forces one (3.4 s).
  - **Context and the previous summary:** the AI never reads the previous summary (PLAN §1.1), so the context does not grow with the patient's history. Keep it that way: an AI step that reads the whole summary would need its own cap.
- **23 Dec 2026:** git repo created (branch `main`), not pushed yet: the GitHub repo must first be created by the user (`gh` is not logged in; SSH push works). Two codici fiscali in the copied LexiCare modules (`src/cmdoc/lexicare/pdf_parser.py` comment, `tests/lexicare/test_imaging_references.py`) were real (found in LexiCare's real reports): replaced by invented codes before the first commit's history was pushed anywhere. Before any push, check every CF-shaped string in tracked files against the real store. 299 tests passed.
