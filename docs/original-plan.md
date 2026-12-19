# AI document intelligence: 5-day implementation plan

Dec 19, 2026 · @Adnan Mashrur Sadad

## Overview

A small, reliable pipeline you can measure beats a big one you can’t. Reviewers will weigh the evaluation report and the failure handling at least as much as the features.

This plan covers the AI Engineer take-home (Task 1.3): process PDFs, images and spreadsheets, extract invoice data, validate it, and serve it through an API and a web UI, all within 5 days.

## Architecture decisions

Pick a stack you can ship fast; the brief allows alternatives if you justify them.

| Layer | Choice | Justification |
| --- | --- | --- |
| Backend | FastAPI (Python) | OCR, pandas and LLM code is all Python, so one language and no extra service boundary. Add one README line on why not NestJS. |
| Queue | Redis + Celery or RQ | Separate `ocr` and `llm` queues so a slow OCR job doesn’t block extraction. |
| Database | PostgreSQL + pgvector | One database for metadata, full-text search (`tsvector`) and semantic search. Simpler to run and transactionally consistent. |
| Storage | Local disk or MinIO | Original files addressed by SHA-256 hash. |
| Frontend | Next.js + TanStack Query | Polls job status (or uses SSE). |
| Deployment | Docker Compose | Setup is a single `docker compose up`. |

*Diagram: Workers do the heavy lifting; one Postgres holds everything (system architecture · 6 components)*

The API only accepts files and enqueues jobs; workers do the OCR and LLM work and write everything to one PostgreSQL database.

## Pipeline (Tasks 1–3)

Every file goes through five stages: ingest, route by type, segment, extract, validate.

1. **Ingest.** Check the real file type from its magic bytes, not the extension. Hash the file to catch duplicate uploads. Enforce a size limit.
2. **Route by type.**
   - **PDF:** PyMuPDF, decided per page. If a page has enough text, take the text layer; otherwise render it at about 300 DPI and send it to OCR. Mixed PDFs are common.
   - **Images (JPG/PNG/TIFF):** OpenCV cleanup first (grayscale, deskew, denoise, adaptive threshold), then PaddleOCR or Tesseract. Iterate through all frames of multi-page TIFFs.
   - **XLSX/XLS/CSV:** openpyxl, xlrd and pandas, one result per sheet. Detect the header row and the encoding or delimiter.
   - **Corrupted files:** wrap each parser, record a typed error (`CORRUPT`, `ENCRYPTED`, `UNSUPPORTED`, `EMPTY`) and mark the job failed without crashing the worker.
3. **Segmentation (the step most people miss).** A 1,000-page PDF is almost certainly many invoices, not one. Split it into invoice boundaries before extraction: check each page for “Invoice No / Page 1 of N” patterns, with an LLM classifying ambiguous pages. Process pages in parallel chunks and stream progress per page.
4. **Extraction.** Call the LLM with a Pydantic schema using structured output.
   - Every field is `value | null`, with a `confidence` and an `evidence` (source text span plus page number).
   - Post-check: if the evidence string doesn’t appear in the source text, set the field to null. This is the concrete proof of “doesn’t invent values”.
   - For spreadsheets, map columns by rules first and use the LLM only when headers are ambiguous.
5. **Validation.** `Decimal` arithmetic with a tolerance of ±0.01.
   - Required fields are present.
   - Each line item’s quantity × unit price equals its line total.
   - Line items add up to the subtotal.
   - Subtotal + tax = total.
   - Dates and currencies parse correctly.
   - Duplicate check: normalised supplier + invoice number, plus the file hash.
   - **Cross-verification** (from the scenario): match records by invoice number across PDF↔PDF and PDF↔Excel and flag fields that don’t agree.
   - Any rule failure or low-confidence field sets the record to `needs_review`.

## Database schema and search (Task 5)

Eight PostgreSQL tables cover metadata, text, results, errors and history; pgvector handles semantic search in the same database.

| Table | Key columns |
| --- | --- |
| `documents` | id, filename, mime type, sha256, page count, status, created\_at |
| `jobs` | id, doc\_id, stage, status, attempts, error\_code, error\_msg, timings |
| `pages` | doc\_id, page\_no, text, method (text layer or OCR), ocr\_confidence |
| `invoices` | doc\_id, page range, extracted fields as JSONB, review status |
| `line_items` | invoice\_id, description, qty, unit\_price, amount |
| `validation_errors` | invoice\_id, rule, severity, details |
| `corrections` | invoice\_id, field, old value, new value, user, timestamp (audit trail) |
| `chunks` | doc\_id, page, text, `embedding vector(384)`, plus a `tsvector` index |

Search combines keyword and field filters (supplier, date range, amount, status) with vector similarity, and merges the two rankings with reciprocal rank fusion.

## API (Task 4)

Seven endpoints cover upload, status, results, search, corrections, retries and review.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | `/documents` | Multipart upload, multiple files |
| GET | `/documents/{id}/status` | Processing progress |
| GET | `/documents/{id}/results` | Extracted fields, line items, validation errors |
| GET | `/search?q=&supplier=&from=&to=&status=` | Keyword, filter and semantic search |
| PATCH | `/invoices/{id}` | Manual correction → re-validate → log to `corrections` |
| POST | `/jobs/{id}/retry` | Reprocess a failed job |
| GET | `/review-queue` | Records flagged `needs_review` |

Retries use exponential backoff; jobs that keep failing go to a dead-letter state. Security basics: API-key or JWT auth, upload limits, a filename allowlist, and no raw file paths in responses.

## Frontend (Task 6)

Four pages are enough to cover every requirement.

1. **Upload:** drag and drop multiple files, with per-file progress.
2. **Documents:** a table with status and live progress.
3. **Detail:** the document viewer on the left, editable fields on the right. Validation errors sit next to the fields they affect; clicking a field jumps to its evidence page.
4. **Search:** filters plus a free-text box.

## Evaluation and testing (Task 7)

No labelled data is provided, so build it from two sources:

1. **Synthetic invoices** you generate (Faker plus HTML→PDF, some rasterised with noise, blur and rotation to simulate scans, plus matching XLSX/CSV versions). They come with perfect ground truth, and you can plant errors on purpose: wrong totals, duplicates, missing fields.
2. **A public sample** such as SROIE receipts or the FATURA invoice dataset, for real-world variety.

Metrics to report:

- Per-field accuracy after normalisation
- Line-item precision, recall and F1
- Validation-rule precision and recall on the planted errors
- p50 and p95 seconds per page, split by text-layer vs OCR
- Success and failure rate by file type
- Throughput on one 1,000-page PDF

Tests: pytest for parsers, OCR, validation and API endpoints (with the LLM mocked), plus failure cases (corrupt, encrypted and empty files, LLM timeouts). Playwright for one end-to-end path through the frontend.

## 5-day schedule

Days 1–2 build the core pipeline; days 3–5 add the surface, evidence and write-up.

- [ ] **Day 1:** Docker Compose, database schema, upload API, queue, PDF/image/spreadsheet parsers working end to end on text
- [ ] **Day 2:** segmentation, LLM extraction with evidence grounding, validation and cross-verification
- [ ] **Day 3:** remaining APIs, search (full-text plus pgvector), synthetic dataset generator
- [ ] **Day 4:** Next.js UI, tests, evaluation run
- [ ] **Day 5:** run on the 1,000-page PDF, README, architecture diagram, eval report, AI-use disclosure, recorded walkthrough

**Cut list if you fall behind:** drop SSE (polling is fine), drop Playwright, and limit cross-verification to PDF↔Excel. Don’t cut the eval report or the evidence grounding; those are what set the submission apart.

**Deliverable 9:** keep a running `PROMPTS.md` from day 1. Writing it from memory on day 5 is painful.
