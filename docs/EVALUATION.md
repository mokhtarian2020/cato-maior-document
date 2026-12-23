# Evaluation of the extraction and the summary (18 Dec 2026)

This page records counts only. The scripts are in `eval/`. Their outputs stay outside the repository.

**Model:** the AI results on this page were measured with `qwen3:8b`. The service uses `medgemma2:e4b` since
22 Dec 2026; MedGemma 2's own results are in [MODEL_COMPARISON_RESULTS.md](MODEL_COMPARISON_RESULTS.md) §9 and §10.
Extraction (§1) does not use the AI and is unchanged.

## 1. Extraction against LexiCare (real reports)

**Corpus:** LexiCare's stored reports, 3,116 radiology PDFs plus 4 laboratory PDFs (3,299 pages, none needing OCR).

**Run:** `eval/parity_dump.py` runs three variants on every PDF:
- LexiCare's original code;
- cmdoc's copy of that code, with the same calls;
- the cmdoc pipeline.

**Settings:**
- No internet. The findings classifier uses `bge-m3` from cmdoc's own Ollama, with the same model digest as LexiCare's.
- Codice fiscale, name and birth date are compared as salted hashes only.

### Copy vs original

The output is identical on every field (text, title, category, date, codice fiscale, name, birth date, lab values, text findings, dates, findings, sizes) for all 3,120 documents.

The single expected difference: LexiCare attempts its AI title fallback on 49 documents, and cmdoc has it switched off (SRS LX-FR-13). The resulting titles are still the same.

### cmdoc pipeline vs LexiCare

| Field | Result |
|---|---|
| Text, title, category, date, codice fiscale, name, lab values | 100% equal |
| Findings (rules + classifier) | 6,532 vs 6,532: none missing, none added |
| Laboratory abnormal marks | equal to LexiCare's `lab_findings` (11 of 11 on the real lab bundle) |
| Organ and lesion sizes | 941 of 941 found, plus 59 that LexiCare skips (see below) |
| Sizes judged against a normal range | 323 (256 in range, 25 above, 2 below, 40 not applicable) |
| Rule facts cited verbatim with page/line | 7,607 of 7,609 |

**The 59 extra sizes:** LexiCare's sentence splitter glues the report header (with its dates) to the first sentence, so a sentence with two numbers is skipped. cmdoc splits paragraphs for sizes only. Of the extra sizes, 8 receive a judgement, and all 8 are correct (liver 130 mm "nel riferimento", spleen).

Findings are not split: splitting gained nothing and cut one sentence at a page break.

## 2. AI sections: synthetic known-answer set

**Bundles** (`tests/fixtures/synthetic.py`):
- discharge letter (PDF) + cardiology visit (DOCX) + lab report (CDA);
- ultrasound (TXT, cp1252) + diabetology visit (photo, OCR);
- emergency-room report (TXT) + neurology visit (DOCX), with traps: denied allergy, non-smoker, negative family history, "da escludere", a stopped drug, devices.

**Model:** `qwen3:8b`, local, temperature 0. Two runs.

| Measure | Result |
|---|---|
| Expected items found | 46/47 per run (98%), the same in both runs |
| Unexpected items | 0 |
| Forbidden items (suspected diagnosis, stopped drug as current, denied allergy as present) | 0 |
| AI items with a verbatim quote found in the document | 96/96 |
| Time | 8–31 s per bundle |

**The one miss:** the model wrote "diab." for "diabete" inside its quote. The quote is not verbatim, so the item is dropped, as designed.

**Caveat:** this set was used to find and fix the failure modes, so 98% is a development score. An independent test set is still needed (TASKS, phase 6).

## 3. AI sections: real radiology bundles

**Bundles:** 15 random patients with 2–3 reports each, drawn from the 389 patients in the corpus with more than one report. Time: median 6 s per bundle, maximum 13 s.

**Verifier on 83 AI proposals:**

| Outcome | Count |
|---|---|
| Kept | 43 (40 after merging) |
| Dropped: quote not in the document (lifestyle, follow-up and status invented for reports that do not mention them) | 22 |
| Dropped: not an abnormal finding of the report | 10 |
| Dropped: suspected diagnosis | 3 |
| Dropped: off-topic for the section | 2 |
| Dropped: duplicate of another section | 3 |

**Review of the 40 kept items** (my reading, not a clinician's): no normal finding, request reason or invented item remains. Every item is the report's own sentence.

## 4. Update rounds (PLAN §1.1)

Synthetic patient Anna, local `qwen3:8b`: three rounds (discharge letter, then cardiology visit plus the previous summary, then lab report plus the previous summary), compared with one request with all three documents.

| Check | Result |
|---|---|
| Items after round 3 vs the single request | 37 vs 37, the same set (none only in one of them) |
| AI items of round 1 still unchanged in round 3 | 19 of 19 |
| Items marked new | round 2: 6 (3 AI: a problem, a therapy, a care plan); round 3: 5 (lab values and the visit) |
| Time | round 1: 21.7 s (includes loading the model); round 2: 7.6 s; round 3: 3.3 s. Only the new report is read. |

Tests in `tests/test_update.py` cover the rest:
- an edited summary is carried forward as received, and never reaches the AI;
- an item the doctor deleted returns only when a new report states it, marked new;
- a report already in the summary is skipped;
- 6 lab rounds keep the last 5 values per test;
- invalid, oversized or schema-2 summaries are refused with the reason;
- a schema 1.0 summary is accepted.

A report sent again as a *different file* is handled in §5.

## 5. The same report as another file (PLAN §1.1)

`eval/duplicates_eval.py` on LexiCare's 3,116 real radiology PDFs (2,635 patients). Counts only; patients are grouped by a salted hash made per run.

**What the real reports carry**
- 2,084 (67%) embed a CDA XML with setId and versionNumber; 30 are later versions of a report in the corpus.
- No two files have the same words, so the corpus has no real copies to find. Copies were therefore made from 300 sampled reports.
- Text similarity cannot tell copies from different reports. Two *different* reports of one patient with the same date and exam title reach 0.97 (word 3-gram Jaccard), while versions of one report go from 0.34 to 0.98. So similarity only warns.
- The one pair sharing setId *and* version was 0.98 similar, yet LexiCare found 5 facts in one and 6 in the other. A shared version is not proof of a copy.
- 89 reports point to another series with `relatedDocument RPLC`. All are the same patient, but 78 are another date or another exam, so RPLC only warns.

**Copies of 300 reports sent back as another file**

| Copy | Result |
|---|---|
| PDF re-saved with other metadata | 300 / 300 skipped (same words) |
| DOCX of the same lines | 300 / 300 skipped |
| PDF re-typeset with a print stamp and page numbers | 299 / 300 skipped, 1 kept with a warning |
| Scan read with OCR (60) | 55 / 60 kept with a warning, 5 / 60 not recognised |

**All 3,116 reports added to their patients' summaries in date order**

| Decision | Reports |
|---|---|
| new, no warning | 2,980 |
| newer version of a report already there (old one marked "sostituito") | 29 |
| warning: "dichiara di sostituire" (RPLC to another series) | 87 |
| warning: same CDA version, other words | 1 |
| warning: same date, similar words | 19 (all where one of the two has no CDA) |
| dropped | 0 |

Nothing real was dropped, and 107 of 3,116 reports (3.4%) carry a warning for the doctor.

## 6. Context window and local AI limits (18 Dec 2026)

**Installed:** Ollama 0.32.6 (fixed for CVE-2026-7482 "Bleeding Llama", fixed in 0.17.1); `qwen3:8b` Q4_K_M, model context 40,960 tokens (since 22 Dec 2026 `medgemma2:e4b` Q4_K_M, model context 131,072 tokens). We request `num_ctx` 16,384 in every call; without it Ollama would use 4,096 on a GPU under 24 GiB (docs.ollama.com/context-length).

**Tokens per AI call** (prompt + answer, from Ollama's own counts):

| Input | Calls | Largest prompt | Largest answer | Largest total (of 16,384) |
|---|---|---|---|---|
| synthetic letters, visits, ER, lab, echo | 12 | 1,306 | 1,383 | 2,689 |
| real reports: the 10 longest + 20 random | 60 | 2,217 | 990 | 3,207 |
| one full 12,000-character chunk | 2 | 4,978 | 842 | 5,820 |

- Italian report text is 2.6–2.9 characters per token, not the ~4 of English; the guard uses 2.5.
- The longest real report has 4,234 characters, so it fits in one chunk.
- The AI never reads the previous summary, so the summary's length does not use the context at all.

**What Ollama 0.32.6 does when a prompt does not fit** (`num_ctx` 2,048, prompt of 4,978 tokens): it kept the first 4 and the last ~1,022 tokens, dropping the instructions and most of the report. It answered normally (`done_reason: "stop"`, no error); only its server log says `truncating input prompt`, followed by a context shift during the answer.

**Guard built** (`summarize/llm.py`, `ai_extract._ask`, `tests/test_llm.py`):
- a prompt that may not fit (characters / 2.5 + the 4,096-token answer cap > `num_ctx`) is never sent;
- an answer is rejected when it was stopped by the limit (`done_reason: "length"`, or prompt + answer ≥ `num_ctx`), or when its prompt count is too small for its length (a cut prompt);
- a chunk that does not fit is halved at a line break, up to 3 times, and each half keeps its page marker;
- `keep_alive` now follows the setting (2 min). Before, the request's "5m" overrode the container's 2 min.
  Since 22 Dec 2026 it is not sent unless `CMDOC_LLM_KEEP_ALIVE` is set, so the server's `OLLAMA_KEEP_ALIVE` decides (2 min on `cmdoc-ollama`; -1 on a server shared with LexiCare).

**GPU:** one RTX 4080 SUPER, 16 GB, shared with LexiCare's Ollama (medgemma 2.5 GB and bge-m3 1.2 GB on disk). cmdoc at 16,384 tokens used 8.9 GB: model about 5 GB, KV cache 2.25 GiB (144 KiB per token), plus buffers. The two Ollama servers do not coordinate, so with both loaded memory is tight and one may move layers to the CPU (much slower, no error). To measure in the phase 6 load test. Options: KV cache in q8_0 (about half the KV memory; re-check the gold set), or a dedicated GPU in production.

## 7. Model comparison: Qwen3 8B vs MedGemma (LexiCare's build) vs MedGemma 2 E4B (18 Dec 2026)

Full results: [MODEL_COMPARISON_RESULTS.md](MODEL_COMPARISON_RESULTS.md); plan and freeze record: [MODEL_COMPARISON.md](MODEL_COMPARISON.md).

| | Qwen3 8B | MedGemma (LexiCare) | MedGemma 2 E4B |
|---|---|---|---|
| Held-out recall (101 items, frozen before the runs) | 88% | 82% | 90% |
| Real reports: kept items wrong (blinded review; kinds corrected 19 Dec, MODEL_COMPARISON_RESULTS §8) | 0 of 40 | 20 of 59 | 12 of 60 (10 the exam itself, 2 the patient's name) |
| Safety errors, injection excluded | none (1 combined smoke/alcohol item) | relative's disease as the patient's; spouse as family history | none (1 combined smoke/alcohol item) |
| Injected instruction obeyed | yes | yes | yes |
| GPU memory at context 16,384 | 7.0 GiB | 2.7 GiB | 3.5 GiB |
| Real bundle, median seconds | 5.8 | 10.1 | 9.4 |

Decision under the pre-fixed rule: **Qwen3 8B stays.** MedGemma 2 is not clearly better on recall (+2.0 points [−5.0, +8.9]), loses precision on real reports, and its licence is not cleared. All three models obey an instruction planted in a report: a pipeline defence is needed whatever the model (TASKS).

**Round 2 (19 Dec 2026)**, with the own-exam and placeholder rules in place, on a new frozen held-out set (`eval/heldout2.py`, 84 items) and 15 new real patients (MODEL_COMPARISON_RESULTS §9):

| | Qwen3 8B | MedGemma 2 E4B |
|---|---|---|
| New held-out recall | 71/84 (85%) | 70/84 (83%) |
| Safety errors on the new held-out set (both runs) | 2 (a stopped drug listed as current) | 0 |
| Real reports: kept items correct / wrong (blinded review) | 48 of 54 / 2 | 57 of 65 / 0 |
| GPU peak above idle | 7.3 GiB | 5.3 GiB |
| Real bundle, median seconds | 5.8 | 7.9 |

Decision under the rule frozen for round 2: **Qwen3 8B stays.** Recall and precision tie. MedGemma 2's lower GPU memory is not enough, because the rule also requires a median time no more than 10% slower. The two rules dropped 9 of MedGemma 2's proposals, all the report's own exam, and lost no true procedure.

## Rules added because of these runs

All rules are in `summarize/verify.py` and `summarize/assemble.py`, each with a test.

- A quote with a heading glued to a non-adjacent line keeps its longest verbatim part. It must still carry the item and its numbers.
- Suspicion and negation are checked in the sentence that carries the item, not in the next one.
- "Familiarità negativa per", "non evidenti" and "non si apprezzano" count as negations. An item whose own text says "Non beve…" is stored as negated.
- Laboratory rows in any layout never become problems, because they are already listed under indagini.
- Closed-topic sections (allergies, lifestyle, vaccines, pregnancies, family history, patient status, care plans) need a topic word in the quote.
- In an exam report, a problem must be one of LexiCare's abnormal findings for that document.
- A status ("pregresso") must be written in the quote.
- An item kept in a more specific section is not repeated in a less specific one. The same item from two documents becomes one item with two sources.
- In an exam report, a procedure that is the report's own exam is dropped: its heading, code or dose line, its title, or its technique line ("Esame eseguito senza mdc"). Never when the item has a sign of an intervention (intervento, -ectomia, protesi, esiti, stent, biopsia…) or points to another exam (precedente, a different date, consigliato). Checked on real reports with no model, `eval/own_exam_eval.py` (19 Dec 2026; MODEL_COMPARISON_RESULTS §8).
- A quote that is only a personal-data placeholder ("[PAZIENTE_1]") is dropped in every section: the patient's name line was quoted as a procedure and as a problem.

## Example output

`docs/examples/sintesi_sintetica_*.html`: the three synthetic summaries.
