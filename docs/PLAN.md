# Cato Maior Document: service plan

Version 0.2, 18 Dec 2026. Status: **plan for approval.** The pipeline (phases 2–4) and the update round (§1.1) are built as a library and CLI; the API is not.

LexiCare is not modified. The modules this service needs are copied from it, and each copy records where it came from.

## 1. Purpose and scope

The service receives 1–3 medical documents of one patient. They can be any kind: radiology, laboratory, discharge letters or specialist visits.

It extracts every clinical item with the LexiCare pipeline and returns a **draft Patient Summary** (Profilo Sanitario Sintetico). Every item in the summary cites its document and page.

The process is asynchronous:
- the service answers `202` immediately;
- it delivers the result later with a signed notification.

Data retention:
- source documents are destroyed once processing ends;
- the summary is destroyed once delivered, or after 24 h at most.

These rules come from SRS §4.

### 1.1 Updates: the client sends back the last summary

The service keeps no summary. The client stores the last summary it received and, when new reports arrive, sends them together with that summary. The service returns the whole updated summary, which the client stores in place of the old one. The cycle repeats for the life of the patient.

- **The returned summary is trusted as it is**, whether the doctor edited it or not (user's decision, 18 Dec 2026). It is only checked to be a valid summary of this schema (major version 1, at most 2 MB). It cannot be checked against the old reports, because the service no longer has them.
- **Only the new reports are read.** A report already in the summary is recognised even as another file (`understand/identity.py`). **Only identical content is dropped; everything else is kept and labelled**, because dropping a real report loses data while showing one twice only costs the doctor a look:

  | Signal | Decision |
  |---|---|
  | same file (SHA-256) | skipped |
  | same words in the same order, ignoring layout, format, print stamps and page numbers | skipped |
  | CDA identity (a CDA file, or the CDA embedded in the PDF, as in 67% of the real reports): same setId, other version | both kept; the lower version is marked "sostituito" and its items show "versione sostituita", whichever arrives first |
  | same setId and version, other words | kept, with a warning (the one real case had different findings) |
  | `relatedDocument RPLC` naming another series | kept, with a warning; never marked replaced (78 of 89 real links join another date or exam) |
  | same exam date and similar words (MinHash of word 3-grams: ≥ 0.80, or ≥ 0.60 with the same exam title), unless both carry different CDA setIds | kept, with a warning naming both documents |

  Text similarity never drops a report: in the real reports, two *different* reports of one patient with the same date and exam title reach 0.97 similarity (for example right and left side), while versions of one report go as low as 0.34. Evidence: EVALUATION §5.
- **Old items pass through unchanged**, text, details and sources included. The AI never sees the old summary, so it cannot rewrite or lose old items over many rounds.
- **Merge rules for new items:**
  - a new item equal to an old one, or contained in a compatible old one, only adds its source to the old item;
  - any other new item is added and marked `new: true` (HTML badge "nuovo"), so the doctor reviews only those;
  - a more specific new item never replaces an old one: both stay visible;
  - an item the doctor deleted comes back only if a new report states it again, and then it is marked new.
- **Items added by the client** (no source, no origin) are kept with `origin: "esterno"` and shown as "fonte non indicata". Sections filled from the clinical record (esenzioni, donazione organi) are kept if the client filled them.
- **Document numbering continues** (D1–D3 in the first summary, then D4…), so every source still points at its document. Document warnings (OCR, missing date, patient not verifiable) are rebuilt from the document list, so their numbers stay right.
- **Growth limit:** the last 5 values per lab test and per vital sign; every item of the other sections. A warning says how many older values were left out.
- `sequence` counts the rounds: 1 for the first summary, +1 at each update. The status is always "BOZZA – non validata" again.
- **Limit:** the service cannot tell whether the summary sent is really the latest one. If the client sends an older one, the items of the reports in between are missing. Sending the latest one is the client's responsibility.

**Out of scope for v1:**
- the stand-alone variant, which keeps the summary per patient on our side;
- FHIR/CDA export (phase 7);
- ICD-9-CM coding.

## 2. Sources this plan follows

| Topic | Source |
|---|---|
| Behaviour, limits, life cycle, NFRs | *SRS Amir* v2, §4 and §5. Where it says "LexiCare", it means this service. |
| Sections of the summary, mandatory or optional | Mediatec FAQ, *Quali sono i dati che vengono inviati con il Patient Summary* |
| Section codes (LOINC) | HL7 Italia, *CDA to FHIR – PSS* StructureMap `cda2fhirPs` (draft 0.1.0, 20 Oct 2026). It gives no cardinalities, so these must be confirmed against the HL7 Italia PSS guide before the FHIR export. |

## 3. Output: the summary

| Section | LOINC | Mediatec | How it is filled from the documents |
|---|---|---|---|
| Dati anagrafici | header | mandatory | Supplied by the caller, never extracted. The documents are used only to check that they belong to the same patient (§4.4). |
| Allergie e intolleranze | 48765-2 | mandatory | AI extraction with negation handling |
| Anamnesi familiare | 10157-6 | mandatory | AI extraction |
| Problemi e diagnosi | 11450-4 | mandatory | AI extraction from conclusions and diagnoses. Active or resolved only when the text says so. |
| Terapie farmacologiche | 10160-0 | mandatory | AI extraction: drug, dose, frequency. Reports cannot tell long-term from short-term use, so an item reads "riportata il ‹data›", never "in corso". |
| Trattamenti e procedure | 47519-4 | mandatory if present | AI extraction |
| Indagini diagnostiche e di laboratorio | 30954-2 | optional | Rules copied from LexiCare: lab values with their ranges and flags; organ sizes compared with `imaging_references` by age and sex; the exam conclusions. |
| Parametri vitali | 8716-3 | optional | Rules: blood pressure, heart rate, SpO₂, temperature, weight, height, BMI. The last 5 values per parameter are shown, as in the Mediatec format. |
| Visite e ricoveri | 46240-8 | optional | Rules: one entry per document, with type, date, facility and ward. |
| Protesi, impianti e ausili | 46264-8 | optional | AI extraction |
| Stile di vita | 29762-2 | optional | AI extraction: smoking, alcohol, physical activity |
| Gravidanze | 10162-6 | optional | AI extraction |
| Stato del paziente | 47420-5 | optional | AI extraction: independence, walking |
| Vaccinazioni | 11369-6 | optional | AI extraction |
| Piani di cura | 18776-5 | in the HL7 map only | AI extraction: recommended follow-ups and checks |
| Esenzioni (57827-8), Donazione organi (42348-3), Persone di riferimento, Reti di patologia (PSSIT99) | — | optional | Rarely found in reports, so they show "Non presente nei documenti". The clinical record fills them. |

**Rules for every section:**

1. **No mention is not a "no".** An empty section reads "Non riportato nei documenti forniti". A section reads "assente" or "nega" only when a cited sentence says so. This follows the Mediatec rule: when no allergies are recorded, the summary says they are *not known*.
2. **Every item has a source.** Each item carries its value, its date and `{document_id, page, verbatim quote}`. If the quote is not found on that page, the item is dropped.
3. **Disagreements stay visible.** When two documents disagree, the newest value comes first and the older ones stay listed with their dates. They are never merged into one value.
4. **Header.** It contains:
   - the AI disclaimer;
   - the status **"BOZZA – non validata"** (LX-FR-07);
   - the model name and version (NFR-16);
   - for each document: type, date and SHA-256;
   - warnings, such as OCR used, unreadable pages, or patient not verifiable.
5. **"Sintesi clinica" paragraph (optional).** Its length follows the `lunghezza` option. It is built only from cited items, and each sentence passes the LexiCare grounding checks. A sentence without a source is removed.

**Formats:**
- v1: versioned JSON for systems, plus ready-to-show HTML;
- later: a FHIR R4 Bundle based on IPS.

## 4. Processing pipeline

1. **Intake** (API, synchronous, under 2 s):
   - authenticate the client and apply rate limits;
   - check the request has 1–3 files and at most 10 MB in total;
   - check each file's real type from its magic bytes, not its name;
   - scan it with ClamAV;
   - check for a repeated request (idempotency);
   - encrypt and store the files;
   - answer `202 {request_id}`.
2. **Text per page** (worker, in a sandboxed subprocess with CPU, memory and time limits):
   - **PDF:** use the text layer; pages with no text get OCR (Tesseract, Italian), and the page is marked "OCR".
   - **DOCX:** read with zip-bomb limits.
   - **TXT:** detect the character set.
   - **CDA2 XML:** parse with `defusedxml`, so XXE and entity expansion are impossible. Read the coded sections directly, because they are more reliable than the narrative.
   - **JPEG/PNG:** apply the EXIF orientation, then OCR.
3. **Document type and date** (LX-FR-05, copied from LexiCare): segmentation, title, type, exam date, codice fiscale.
4. **Same patient:**
   - a codice fiscale in a document that differs from the caller's patient fails the request with "documento di altro paziente";
   - a document with no codice fiscale gets a warning.
   - Summaries never mix patients.
5. **Pseudonymisation** (LX-FR-13): names, codici fiscali, addresses and phone numbers become tokens before any AI call. The real values are restored only in the final summary.
6. **Rule-based extraction:**
   - lab values, with ranges, flags and LOINC codes (`loinc_mapper`);
   - measurements compared with references;
   - vital signs and dates;
   - negation.
7. **AI extraction:**
   - a local model through Ollama, with output constrained to a JSON schema;
   - one call per document and per group of sections;
   - every item must quote its text and page;
   - temperature 0 and a fixed seed;
   - an explicit context window (`num_ctx` 16,384) and answer cap (4,096 tokens). Ollama cuts an over-long prompt silently, so a prompt that may not fit is never sent, every answer is checked against Ollama's token counts, and a chunk that does not fit is halved (EVALUATION §6).
8. **Verification.** An item is kept only if:
   - its quote is on the cited page (after normalisation);
   - its value and date appear in the quote;
   - the negation check agrees.

   Rejected items are counted, never logged as text.
9. **Merge.** Items are deduplicated across documents by normalised term and date, then sorted and placed in their sections. With a previous summary, the new items are joined to the old ones by the rules of §1.1, by code only, never by the AI. The clinical paragraph is checked.
10. **Close.** The result is encrypted, the state becomes *Completata*, the sources are destroyed (§7) and delivery starts.

## 5. Architecture

There is one codebase with four process roles; each role scales on its own:

| Component | Job | Scaling |
|---|---|---|
| `api` | FastAPI intake, status, cancellation, pull, acknowledgement | stateless, N replicas |
| `worker` | steps 2–10 | N per CPU/GPU, with a cap on concurrent model calls |
| `dispatcher` | signed notifications and retries | 1–2 |
| `reaper` | deadlines: sources gone within 5 min, summaries at 24 h, stuck jobs | 1 (leader lock) |
| PostgreSQL 16 | registered clients, requests and their states, queue (`SKIP LOCKED`), encrypted files, audit | primary + standby |
| Redis | rate limits, nonces already seen | 1 |
| ClamAV `clamd` | antivirus (NFR-11) | 1 |
| Ollama | local model on our GPU. It runs on our own servers in the EU with no outside provider, which meets NFR-05. | 1 per GPU |
| nginx | TLS 1.2/1.3, client certificates, body limit of 13 MB (10 MB of files + 2 MB previous summary) | 1–2 |

**Why the queue is in Postgres and not RabbitMQ or Kafka:**
- the state change and the queue entry commit in one transaction;
- the design is already proven in LexiCare;
- the expected load (≤ 30 requests/min per client) is far below its limits.

We would revisit this above about 50 requests per second.

**Overload:** the queue has a depth limit. Beyond it the API answers `503` with `Retry-After`. Clients are served in round-robin order, so one client cannot starve the others.

**States** (SRS §4.5): In coda → In elaborazione → Completata → Consegnata, or Consegna fallita → Scaduta. A request can also end as Fallita or Annullata. Each change happens in one transaction and records its time.

## 6. API v1

The OpenAPI contract is written first. Errors follow RFC 9457.

| Call | Effect |
|---|---|
| `POST /v1/summaries` | Multipart request: 1–3 files plus JSON `{client_ref, patient{cf, sesso, data_nascita}, options{tipo, lunghezza, lingua}}`, an optional part `previous_summary` (the last summary JSON received, at most 2 MB, §1.1), and an `Idempotency-Key` header. Returns `202 {request_id, status}`. Errors: `413`, `415` or `422` with the reason (also for an invalid previous summary), `429`, `503`. |
| `GET /v1/summaries/{id}` | State and times (LX-FR-11) |
| `GET /v1/summaries/{id}/result` | Fallback pull channel, for up to 24 h |
| `POST /v1/summaries/{id}/ack` | Confirms receipt; the summary is deleted at once |
| `DELETE /v1/summaries/{id}` | Cancels a request that has not finished |
| Notification to the registered URL | `POST` with the result and the headers `webhook-id`, `webhook-timestamp`, `webhook-signature` (HMAC-SHA256, Standard Webhooks format). A `2xx` answer counts as delivered. Retries after 1 min, 5 min, 15 min, 1 h and 6 h, for at most 24 h. |
| `/health`, `/ready`, `/metrics` | Internal network only |

**Repeated requests (LX-FR-04):**
- the pair (client, `Idempotency-Key`) is unique for 24 h;
- the same key with a different body gets `409`;
- with no key, the same client, file hashes and `client_ref` within 10 min return the same `request_id`.

## 7. Security

| Risk | Control |
|---|---|
| Unknown caller (LX-FR-01) | Each client is registered with a client certificate from a private CA (with a revocation list) and an HMAC request signature (timestamp + nonce), copied from LexiCare `request_signature`. |
| Replayed requests | Nonces are kept in Redis for 5 min; the clock skew allowed is 300 s. |
| Malicious files | The checks are: magic bytes, ClamAV, and a parser sandbox (subprocess with resource limits, no network, tmpfs). Limits: at most 200 pages, at most 50 MP per image, a zip compression-ratio limit, and XML only through `defusedxml`. |
| SSRF through notifications (NFR-09) | Notifications go only to URLs registered for the client, and only over HTTPS. DNS is resolved at connect time, and private, loopback, link-local and metadata addresses are refused. Redirects are not followed, and outgoing traffic goes through one proxy. |
| Data at rest | AES-256-GCM, with **one key per request**, wrapped by a master key. Deleting the request deletes its key, so copies left in the WAL or in backups become unreadable. This *crypto-shredding* is what makes "deleted within 5 minutes" (LX-FR-08) true for backups too. |
| Clinical data in logs | Logs, errors and traces never contain clinical text, file names, codici fiscali or request bodies. They hold only the request id and hashes, and an automatic test scans the logs for leaks. |
| Audit (NFR-15) | An append-only table with a hash chain records who, when, outcome, file SHA-256, size and deletion time. It never holds content. |
| Containers | Non-root user, read-only file system, tmpfs work folder, no extra capabilities, no core dumps. Base images pinned, a lock file, and an SBOM with a vulnerability scan in CI. |
| Instructions hidden in a document | The model has no tools and no network, its output follows a fixed schema, and every item must be quoted from a source. Injected text cannot add uncited content. |

## 8. Proposed values for the empty NFRs (to confirm with the team)

| NFR | Proposal |
|---|---|
| NFR-04 Privacy | Retention: sources ≤ 5 min after the end, summary ≤ 24 h, audit 10 years (to confirm). Backups unreadable through crypto-shredding. |
| NFR-12 Performance | `202` within 2 s (p99). A summary of 3 documents with ≤ 30 pages in total within 3 min (p95) on one GPU, to be measured in phase 6. |
| NFR-13 Scalability | `api` and `worker` scale horizontally, and throughput grows with the number of GPUs. Overload answers `503` with `Retry-After`. |
| NFR-14 Availability | 99.5%. An accepted request is never lost, thanks to the durable queue and retries. |
| NFR-17 Regulatory | Before production, decide whether this is medical-device software under the MDR (rule 11) and how the EU AI Act classifies it. This is the team's or the legal adviser's decision. |

## 9. What is copied from LexiCare

The modules are copied, not imported, and each file header names its origin.

| LexiCare file | Use here | Change needed |
|---|---|---|
| `core/pdf_parser.py` (3,100 lines) | text, OCR, codice fiscale, title, dates, type, lab values | split into modules, output per page, remove the AI fallback for the title |
| `core/report_segmenter.py` | sentences, clinical body | none (no dependencies) |
| `core/clinical_values.py` | typed values | none |
| `core/imaging_references.py` + `data/imaging_references.json` | organ sizes compared with references by age and sex | none (checked against official sources on 14 Dec 2026) |
| `core/rag_context.py` (part) | measurement extraction | copy only the extraction functions |
| `core/anonymizer.py` | pseudonymisation | none |
| `core/ner_pipeline.py` | negation | none |
| `core/grounding.py` (part) | sentence checks | detach from `icd10_client` and `finding_classifier` |
| `core/loinc_mapper.py` | LOINC codes for lab tests | none |
| `core/crypto.py` | AES-GCM | add one key per request |
| `auth/request_signature.py`, `auth/rate_limit.py` | HMAC signatures, rate limits | one secret per client |
| `core/job_queue.py` | queue pattern | new table, retry schedule from the SRS |

Each module's tests come with it, using only synthetic text.

## 10. Repository layout

```
cato maior document/
├── docs/        PLAN.md, ARCHITECTURE.md, SECURITY.md, DPIA_INPUTS.md, HANDOFF.md
├── api/         openapi.yaml
├── src/cmdoc/
│   ├── api/         routes, schemas, authentication
│   ├── ingest/      limits, real file type, antivirus, idempotency
│   ├── extract/     pdf, docx, txt, cda, image → pages
│   ├── understand/  segmenter, type/date, lab values, measurements, vital signs, negation, pseudonymiser
│   ├── summarize/   model client, prompts, schemas, verifier, assembler, renderer
│   ├── deliver/     signer, SSRF guard, dispatcher
│   ├── store/       models, migrations, encryption, audit
│   └── jobs/        queue, state machine, worker, reaper
├── tests/       unit, contract, security, end-to-end (synthetic files only)
├── eval/        gold-set format and scorer (real reports stay outside git)
└── deploy/      Dockerfiles, compose, nginx
```

The folder name contains spaces, so the Python package is `cmdoc`. The folder becomes a git repository with a private remote only.

## 11. Phases

Each phase ends with its tests passing and the docs updated.

| Phase | Delivers | Done when |
|---|---|---|
| 0 | Repository, CI, compose skeleton, OpenAPI contract, database schema | the contract has been reviewed |
| 1 | Intake and life cycle: clients, authentication, limits, idempotency, `202`, states, status, cancellation, encrypted storage, audit, reaper | tests for LX-FR-01–04, 08, 10 and 11 pass |
| 2 | Text extraction per format, with pages and OCR; document type and date; same-patient check | every format's test file gives the right text and the right page references |
| 3 | Rule-based extraction (lab values, measurements, vital signs, negation) and pseudonymisation | the copied LexiCare tests pass in their new home |
| 4 | AI extraction, verifier, assembly, HTML, request options | every item shown has a source, and uncited items are dropped (tests) |
| 5 | Delivery: signature, retries up to 24 h, SSRF guard, pull channel, acknowledgement | LX-FR-09 tests pass, including a receiver that is down |
| 6 | Hardening and evaluation: tests for file bombs, XXE, SSRF and replay; load test; gold-set scores; DPIA inputs | targets met, or the gaps written down |
| 7 (later) | FHIR R4 export; ICD-9-CM codes and "maggior tutela" flags | — |

## 12. Evaluation before any clinical use

- **Gold set:** 50 bundles of 1–3 de-identified documents from LexiCare's local corpus, kept outside git. The items are annotated by section, and doubtful cases are marked for the colleague.
- **Metrics per section:** precision and recall.
- **Citation check:** every item shown must have its quote on the cited page; the target is 100%.
- **Other checks:** negation errors, and detection of a document from another patient (100% on a planted set).
- **Reporting:** bootstrap confidence intervals, the same method as in LexiCare.

## 13. Decisions

| # | Question | Recommendation |
|---|---|---|
| 1 | Output format | JSON and HTML now; FHIR later |
| 2 | AI model | Local only (Ollama on our GPU). The model is chosen by gold-set score among models whose licence allows commercial use. |
| 3 | PDF library | LexiCare uses PyMuPDF, which is AGPL-3.0. For a service offered to another company, that means complying with the AGPL or buying Artifex's licence. Recommended: `pypdfium2` (Apache-2.0/BSD) for text and page images in the new service. |
| 4 | Patient identity | The caller sends the codice fiscale. It is used only for the same-patient check, then stored only as an HMAC. |
| 5 | Stand-alone variant (summary kept) | Not in v1 |
| 6 | Updates | **Decided (user, 18 Dec 2026):** the client sends back the last summary with the new reports; what comes back is trusted, edited or not (§1.1). Growth limit: last 5 values per lab test and vital sign (recommended, built). |
