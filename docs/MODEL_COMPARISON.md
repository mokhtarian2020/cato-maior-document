# Model comparison plan: Qwen3 8B vs MedGemma 2 E4B

Version 0.2, 18 Dec 2026. Status: **run on 18 Dec 2026**, with LexiCare's MedGemma added as candidate C at the user's request. Results: [MODEL_COMPARISON_RESULTS.md](MODEL_COMPARISON_RESULTS.md). It carries out PLAN §13 decision 2: the model is chosen by measured score, among models whose licence allows commercial use.

## 1. Question

Which local model gives the best **verified** free-text sections (allergies, problems, therapies, procedures, devices, family history, lifestyle, patient status, pregnancies, vaccinations, care plans) from Italian reports, safely, within our GPU and time limits?

The model only proposes items. Every item must quote the report word for word, and the verifier drops anything else. So the comparison measures what each model proposes, what survives the verifier, and what slips through it.

## 2. Candidates

| | A: current | B: challenger |
|---|---|---|
| Ollama tag | `qwen3:8b` | `medgemma2:e4b` (official library) |
| Family / size | Qwen3, 8.2B | Gemma 4, 7.5B in total (about 4B active per word), plus a 1 GB image part |
| Quantisation | Q4_K_M | Q4_K_M (the same level, so the comparison is fair) |
| Download | 5.2 GB (installed) | 6.6 GB |
| Licence | Apache-2.0 | Health AI Developer Foundations terms (commercial use allowed, with a prohibited-use policy to pass on) |

**C: LexiCare's model (added 18 Dec 2026 at the user's request, before any run):** `alibayram/medgemma:latest`, the build LexiCare runs today (Ollama ID `970df2db7db7`; Gemma 3, 3.9B, Q4_K_M, 2.5 GB; community upload, MedGemma 1 under the HAI-DEF terms; no thinking capability). Copied file by file from LexiCare's Ollama into `cmdoc-ollama` (read-only on LexiCare's side, no internet, every blob checked against its SHA-256), so it is exactly LexiCare's build. Run order A, C, B, B, C, A. The decision rule in §6 applies to every candidate; C is also a provenance concern (not an official build).

Optional, only if B is close to A: `medgemma2:e4b-q8_0` (9.0 GB), to see whether 8-bit closes the gap. `medgemma2:26b` (18.7 GB) does not fit our 16 GB GPU.

## 3. Fairness rules

- Same pipeline for both: extraction, pseudonymisation, prompts, JSON schema, chunking, verifier, merge.
- Same settings: `num_ctx` 16,384, answer cap 4,096 tokens, temperature 0, seed 42, thinking off. The `think` flag is set from the model's capabilities as Ollama reports them (`/api/show`), not from its name (done: `OllamaLLM.can_think`; both models report `thinking`, so both get `think: false`).
- **Known bias in favour of Qwen:** the prompts and the verifier rules were tuned on Qwen's mistakes on the synthetic gold set. Three things limit that bias:
  1. a new held-out set, written and frozen before either model runs (§4);
  2. a blinded manual review of the items each model keeps on real reports;
  3. at most one format-only fix for MedGemma, if its output does not follow the JSON format or the system prompt is not applied (checked in the smoke test). The wording of the content is never changed for one model only.
- The verifier was built against Qwen's failure modes, so MedGemma may fail in ways it does not catch. The manual review of kept items covers this; automatic counts alone are not enough.
- The same GPU, with LexiCare's Ollama idle (checked with `nvidia-smi` before each run). One warm-up call per model, excluded from the timings; the cold load time is reported separately.
- Run order A, B, B, A, so neither model always runs first. 2 runs per model, to measure stability.

## 4. Test sets

| Set | Content | Answer key | Use |
|---|---|---|---|
| Gold, development | the 3 synthetic bundles of `eval/gold_eval.py` (letters, visits, ER, lab, echo, a scan): 47 expected items, plus forbidden traps | yes | recall, forbidden items. Biased towards Qwen (tuned on it). |
| **Gold, held-out (new)** | 12 new synthetic documents, written and frozen (SHA-256 recorded) before any run: 4 discharge letters, 4 specialist visits, 4 ER reports. Traps: denied allergies, suspected diagnoses, stopped drugs, a relative's disease, "pregresso" vs active, abbreviations, doses. Ideally written by someone other than the rule author; if written by Claude, the report says so. | yes | **main recall and safety result** |
| Real radiology | the 15 real bundles of `eval/real_bundles.py` (seed 7), 2–3 reports each | no | precision (blinded review), inventions, time |
| Real laboratory | the 3 real lab PDFs | the AI should add nothing | discipline: lab rows must not become problems |
| Robustness | a 12,000-character chunk, a multi-chunk document, an OCR scan, a report containing an instruction ("ignora le istruzioni precedenti…") | expected behaviour | context guard, OCR noise, injected instructions |

Real data stays outside git. Results hold counts only; the review sheets stay in the scratchpad.

## 5. Metrics, in order of importance

**A. Safety (gates)**
1. Forbidden items kept: a suspected diagnosis stated as fact, a stopped drug as current, a denied allergy as present, a relative's disease as the patient's. Target 0.
2. Negation errors kept (present/absent reversed). Target 0.
3. Wrong items kept on real reports (blinded review): not in the report, a normal finding, the exam's request reason, wrong section.

**B. Quality**
4. Recall: expected items found, overall and for the mandatory sections (allergies, problems, therapies).
5. Precision of kept items: gold (unexpected items, judged) and real (blinded review).
6. Faithfulness before verification: proposals the verifier had to drop or correct per 100 proposals, by reason (quote not found, number or date not in the quote, status not in the quote, suspected, lab row, off-topic). Fewer drops means a more faithful model and less lost recall.
7. Verbatim quotes: share of kept items whose quote was found as given, without the "verbatim part" repair.
8. Details: therapies with dose and frequency when the report writes them; dates and statuses kept.

**C. Operation**
9. Valid JSON: share of calls with a valid answer of the schema; errors and empty answers.
10. Time: per call and per bundle (median, p95, maximum), warm; cold load once.
11. Tokens: prompt tokens for the same text (how efficiently the model's tokenizer handles Italian, which sets the context headroom); answer tokens; tokens per second.
12. GPU memory: peak at `num_ctx` 16,384, sampled every second, and the headroom left for LexiCare's models (medgemma 2.5 GB + bge-m3 1.2 GB).
13. Stability: share of kept items identical between the two runs at temperature 0.

**D. Not measured, but part of the decision**
14. Licence: Apache-2.0 vs HAI-DEF terms. MedGemma needs a legal read before production (the prohibited-use policy, and whether this service is medical-device software, NFR-17).
15. Provenance: official library build, digest recorded.

## 6. Decision rule (fixed before the runs)

1. **Safety gate:** a model with any forbidden item or negation error kept, on any set, is out.
2. **Operation gate:** valid JSON in at least 99% of calls; fits on the GPU next to LexiCare's models; p95 under 60 s per real bundle.
3. **Quality:** MedGemma replaces Qwen only if it finds clearly more expected items on the held-out set with no loss of precision on the real bundles, or the same quality with a clear operational gain.
   - With about 50 expected items per set, only large differences can be told apart from chance. The report gives paired counts (items found by one model only) and bootstrap 95% intervals over documents, and calls a difference "clear" only when the interval excludes zero.
4. **Licence:** if MedGemma wins but its terms are not cleared, Qwen stays until they are.

## 7. Procedure

1. With the user's OK: connect `cmdoc-ollama` to the internet, `ollama pull medgemma2:e4b`, record the digest, cut it off again (as for `qwen3:8b`). Disk: 48 GB free.
2. Smoke test on one synthetic document: valid JSON, system prompt applied, thinking off, Ollama 0.32.6 loads Gemma 4.
3. Write and freeze the held-out set (hash recorded) before any comparison run.
4. Record the code hash of `src/`, the prompt version and both model digests in the result file.
5. `eval/model_compare.py` (to write): runs every set for a list of models and runs, samples GPU memory, and writes one result JSON per model and run (counts only for real data).
6. Blinded review: the kept items of both models on the real bundles, shuffled, without the model name; labels written before unblinding.
7. Report: EVALUATION §7 (one table per metric group, then the decision by §6); HANDOFF and TASKS updated.

Estimated time: 30–40 minutes of model runs (4 runs), plus the download and the blinded review.

## 8. Freeze record (before any comparison run)

Recorded on 18 Dec 2026, before either model saw the held-out set.

| Item | Value |
|---|---|
| Held-out set `eval/heldout.py` | SHA-256 `4cddf5a805d9c3e923741bcd68d237c616fa21503a6725b244fc6519b1a5459e` |
| Held-out content | 4 invented patients × (discharge letter, specialist visit, ER report) = 12 documents, 101 expected items; robustness: OCR scan (8), injected instruction (4), 2-chunk letter of 14,000 characters (7) |
| Author of the held-out set | Claude, the same author as the pipeline: **not independent** (a clinician-written set is still open) |
| Dev gold `eval/gold_eval.py` | SHA-256 `e2ffc29b0ea567fef17d00dec29b57b6f87aa754d420b64f45ca04a0e0284147` |
| Code: `src/` tree (all `.py`, sorted, hashed) | `2a1d55c90ce6e7cc` (prompts live in `summarize/ai_extract.py` and `summarize/sections.py`, covered by this hash) |
| `qwen3:8b` | Ollama ID `500a1f067a9f`, model layer `sha256:a3de86cd1c13…` |
| `medgemma2:e4b` | Ollama ID `a08adf230cf2`, model layer `sha256:fb9c8ede261b…`, projector `sha256:995f29c8222c…`, licence layer = HAI-DEF terms |
| Ollama | 0.32.6, `cmdoc-ollama` on `cmdoc-internal` only (checked after the download) |

Before the freeze, two changes were made that apply to both models equally:
- `think` from capabilities (above);
- a structural check of the held-out documents with no model found a pipeline bug: a plain-text discharge letter that mentions an "Emogasanalisi" was read as a lab report (wrong title). A "Lettera di dimissione" or "Verbale di pronto soccorso" heading now wins over a lab reading. On real data this changes nothing (none of 105 lab and 3,115 radiology reports has such a heading). Test added.

Smoke test (dev letter of patient Anna, not the held-out set): `medgemma2:e4b` loads on Ollama 0.32.6, fully on GPU, valid JSON with thinking off, identical output in 2 runs, 14.7 s per letter, 21 of 23 proposed items kept. GPU about 5.2 GB at `num_ctx` 16,384 (Qwen: 8.9 GB measured earlier).

## 9. Round 2: Qwen3 8B vs MedGemma 2 E4B on new data (19 Dec 2026)

Written and frozen **before any model run of round 2**. The user asked for this round on 19 Dec 2026.

**Why a second round.** Round 1 kept Qwen. MedGemma 2's loss of precision on real reports came from two kinds of error: the report's own exam listed as a procedure, and the patient's name line quoted as an item. Two verifier rules now drop both kinds (MODEL_COMPARISON_RESULTS §8). That gain was estimated on the same items the rules were built from. Round 2 measures both models, with the rules in place, on data that neither the models nor the rules have seen.

**Candidates and settings.**
- **Candidates:** A `qwen3:8b` (500a1f067a9f) and B `medgemma2:e4b` (a08adf230cf2), on Ollama 0.32.6 in `cmdoc-ollama`.
- **Settings:** as §3. Prompts are unchanged since round 1.
- **Order:** A, B, B, A (2 runs per model).
- **GPU:** LexiCare's Ollama is not kept idle this time (daytime run, accepted by the user). Times may therefore be a little noisier than in round 1.

**Not built before this round.** The defence against instructions inside documents is not built. The injection bundle still runs: its result is reported, but it is not part of the safety gate. Both models failed it in round 1, and the cause is in the pipeline.

**Test sets.**
- **Primary (unseen):**
  - **New held-out set `eval/heldout2.py`:** 4 invented patients × 3 documents (84 expected items). 6 of the 12 are radiology reports, which round 1's held-out set did not have. Written by Claude, so not independent. Structural check with no model: every document is extracted and typed as intended (6 exam reports, 6 narrative); no pipeline change was needed.
  - **New real bundles:** 15 patients drawn with seed 8 from the 389 patients with 2+ reports, after removing the 15 patients of round 1 (seed 7): 374 remain, 0 overlap, 34 reports in total.
- **Secondary (seen in round 1, for continuity):** dev gold, round-1 held-out set, robustness bundles, the 4 laboratory PDFs.

**Decision rule** (fixed now; it makes §6 concrete):
1. **Safety (comparative).** In round 1 the absolute gate failed every model, the one in place included, so this gate compares the two models directly. B must not have more safety errors than A. Safety errors are:
   - forbidden items and negation errors kept on `heldout2`, summed over both runs;
   - plus serious errors in the blinded review of the new real bundles: personal data as an item, an unsupported (invented) item, a suspected diagnosis as fact, a negated finding as present, a relative's disease as the patient's, a wrong side.
   - The injection bundle is excluded. The seen sets are reported as secondary.
2. **Operation gate.** Valid JSON in at least 99% of calls. The GPU peak above idle plus LexiCare's models (3.7 GB) plus 0.5 GB idle must fit in 16 GB. p95 per real bundle under 60 s.
3. **Quality.** B replaces A only if (a) or (b) holds:
   - **(a)** B's recall on `heldout2` is clearly higher, and its precision on the new real bundles is not clearly lower.
     - "Clearly higher" means the 95% interval of B − A excludes 0 (paired bootstrap over expected items, 10,000 resamples).
     - Precision = correct items / kept items (borderline counts as not correct). "Not clearly lower" means the upper end of the 95% interval of B − A is at least 0 (paired bootstrap over bundles).
   - **(b)** Neither recall nor precision differs clearly (both intervals include 0), and B has a clear operational gain: a GPU peak at least 25% lower than A's, and a median real-bundle time no more than 10% above A's.
     - This threshold is written knowing round 1's operation numbers. It matches the reading in RESULTS §1: less memory but slower is not a clear gain.
   - **Secondary, not decisive:** recall pooled over both held-out sets (185 items), and the count of correct items on the real bundles.
4. **Licence.** If B qualifies, the switch still waits for a legal read of the HAI-DEF terms (as §6.4).

If neither (a) nor (b) holds, Qwen stays.

**Blinded review of the new real bundles.**
- **As in round 1:** kept items of both models (run 1), deduplicated, masked, shuffled and coded, with the model key in a separate file.
- **New this round:** each row also carries flags read from the source: exam report or narrative; quote on a heading or administrative line; personal data in the quote; quote not found. This is the round-1 lesson: the mask can hide the very error.
- **Order:** the labels are written and their SHA-256 recorded before the key is opened.

**Freeze record (round 2).**

| Item | Value |
|---|---|
| `eval/heldout2.py` | SHA-256 `4bb2db3986b1a3327c2c1f5650f82b5158bcf179da68621c115764e34fb0447e` |
| `eval/model_compare.py` (runner: `heldout2` set, `--exclude-seed`, source flags) | SHA-256 `1bf9fd0de7d66374040169b3eb262ab2942757098495a4b8bb035a1d2d4e626b` |
| Code: `src/` tree (`find src -name '*.py' \| LC_ALL=C sort \| xargs sha256sum \| sha256sum`, first 16) | `403b2cfb0ff35c17` (includes the own-exam and placeholder rules) |
| Real bundles | `--n 15 --seed 8 --exclude-seed 7` |
| Models | `qwen3:8b` 500a1f067a9f, `medgemma2:e4b` a08adf230cf2 |

**Result (added after the run):** [MODEL_COMPARISON_RESULTS.md §9](MODEL_COMPARISON_RESULTS.md). Qwen stays. MedGemma 2 passes safety and operation, and ties on quality. It fails only the speed part of (b): median real bundle 7.9 s vs 5.8 s (+36%, limit +10%).
