# Implementation plan: AI document intelligence (Task 1.3)

Built from `AI document intelligence 5-day implementation plan.md`. That doc's architecture stays as it is. This file fixes the open choices, orders the work into milestones that each end in a working, tested commit, and sets up the phone workflow.

## 1. Before you leave the desk (things only you can do)

| # | What | Why |
|---|------|-----|
| 1 | **Install Docker Desktop** (WSL2 backend), start it, and set it to start on login | Not installed on this machine. Everything runs on `docker compose`. Needs admin rights and possibly a reboot, so it can't be done from the phone. |
| 2 | **Put your LLM API key in `.env`** (I'll create `.env.example`; you copy it and paste the key) | I never type keys. Without it, extraction is limited to the mocked LLM. |
| 3 | **Drop the original assessment brief** (PDF or text) into this folder | I only have your plan. I'll check every deliverable (incl. "Deliverable 9") against the real brief. |
| 4 | **Power settings:** plugged in, sleep off, lid-close = do nothing | Remote Control only works while this PC is awake. I'll also hold keep-awake during long runs. |
| 5 | Optional: **create an empty private GitHub repo** and tell me its name | Lets you read code/diffs on your phone and gives us CI. Without it I commit locally only. |

## 2. How we'll work from your phone

- **One milestone per message from you.** You send "go M3" (or tap the button); I build it, run the tests, commit, and reply with a short status: what works, test results, anything I couldn't verify.
- **Every status ends with at most one question** with buttons, so you can answer with a tap.
- **Long jobs** (Docker builds, the 1,000-page run, the eval) run in the background. I report when they finish; you don't need to poll.
- **Reports and screenshots** (eval report, UI screenshots) are sent as files so they open on your phone.
- **Nothing is pushed, published or downloaded** (datasets, models) without a yes from you in chat.

## 3. Decisions locked in (where the doc left a choice)

| Area | Choice | Reason |
|------|--------|--------|
| Queue | **Celery + Redis**, queues `ingest`, `ocr`, `llm` | Built-in retry with exponential backoff, `acks_late`, and per-queue workers. RQ would need those written by hand. |
| OCR | **Tesseract 5** + OpenCV preprocessing, behind an `OcrEngine` interface | Small image, runs reliably on CPU in Docker, gives per-word confidence. PaddleOCR can be swapped in later if the eval shows it's needed. |
| LLM | **Claude** via tool-use structured output: Sonnet for extraction, Haiku for page classification. Behind an `LlmClient` interface with a deterministic mock for tests | Cheap classification, strong extraction, and tests never hit the network. *(Change if your key is for another provider.)* |
| Embeddings | **bge-small-en-v1.5 (384-dim) via fastembed** (ONNX, no PyTorch) | Matches `vector(384)` in the schema, runs locally, needs no key. |
| DB layer | SQLAlchemy 2 + **Alembic** migrations | Schema is versioned and reproducible from `docker compose up`. |
| Storage | Local Docker volume, content-addressed by SHA-256 | MinIO adds a service with no grading benefit. Kept behind a `Storage` interface. |
| Synthetic PDFs | Faker + Jinja2 HTML → **WeasyPrint**; scans via PyMuPDF raster + OpenCV noise, blur, rotation | Exact ground truth, errors planted on purpose. |
| Auth | API key header (`X-API-Key`) | Meets the "security basics" without a login system. |
| Frontend | Next.js (App Router) + TanStack Query + **pdf.js viewer**, polling | Polling first; SSE only if time allows (it's on the cut list). |
| Python tooling | `uv`, ruff, pytest, pytest-cov | Fast and reproducible. |

## 4. Milestones

Each milestone ends with: tests passing, a commit, and a status message to you. "Done when" is the check I run before reporting.

### M0 · Skeleton (½ day)
- Repo layout (below), `git init`, `.env.example`, `.gitignore`, `PROMPTS.md` and `DECISIONS.md` started.
- `docker-compose.yml`: `api`, `worker-ocr`, `worker-llm`, `postgres` (pgvector image), `redis`, `web`.
- Alembic migration for all 8 tables + `tsvector` and HNSW indexes.
- **Done when:** `docker compose up` brings everything up healthy and `GET /health` reports DB and Redis OK.

### M1 · Ingest and parsers (1 day)
- `POST /documents`: multipart, multiple files, size limit, magic-byte type check, SHA-256 dedupe, filename allowlist.
- Parsers: PDF per-page text layer vs OCR at 300 DPI; images with OpenCV cleanup and every TIFF frame; XLSX/XLS/CSV per sheet with header-row, encoding and delimiter detection.
- Typed errors `CORRUPT / ENCRYPTED / UNSUPPORTED / EMPTY`; job marked failed and the worker keeps running.
- `GET /documents/{id}/status` with per-page progress.
- **Done when:** pytest covers each parser plus corrupt, encrypted and empty files; a mixed PDF, a scan and an XLSX run end to end into `pages`.

### M2 · Segmentation, extraction, grounding (1 day)
- Page splitter: regex rules ("Invoice No", "Page 1 of N", new supplier header), Haiku only for ambiguous pages; pages processed in parallel chunks.
- Pydantic schema, every field `{value|null, confidence, evidence{text, page}}`.
- **Grounding check:** evidence not found in the source text (after whitespace/case normalisation) → field set to null and logged. Unit-tested.
- Spreadsheets: rule-based column mapping, LLM only for ambiguous headers.
- **Done when:** a 3-invoice PDF splits into 3 records; a test proves an invented value is nulled.

### M3 · Validation and cross-verification (½ day)
- `Decimal` rules at ±0.01: required fields, qty × price, line sum = subtotal, subtotal + tax = total, date and currency parsing.
- Duplicates: normalised supplier + invoice number, and file hash.
- Cross-verification by invoice number across PDF↔PDF and PDF↔Excel, with mismatched fields flagged.
- Any failure or low confidence → `needs_review`.
- **Done when:** each rule has a passing and a failing test.

### M4 · Remaining API and search (½ day)
- `GET /results`, `PATCH /invoices/{id}` (re-validates and writes to `corrections`), `POST /jobs/{id}/retry`, `GET /review-queue`, dead-letter state after N attempts.
- Chunking + embeddings; `/search` = keyword (`tsvector`) + filters + vector similarity merged with RRF.
- **Done when:** API tests for all 7 endpoints pass with the LLM mocked; OpenAPI docs render.

### M5 · Synthetic data generator (½ day)
- 5+ invoice templates; clean PDFs, rasterised "scans", matching XLSX/CSV; planted errors (wrong totals, duplicates, missing fields, PDF↔Excel mismatches) recorded in ground-truth JSON.
- A 1,000-page multi-invoice PDF.
- **Done when:** `make dataset` produces the set deterministically from a seed.

### M6 · Frontend (1 day)
- Upload (drag and drop, per-file progress), Documents (live status), Detail (pdf.js left, editable fields right, errors next to fields, click a field → jump to its evidence page), Search, Review queue.
- **Done when:** one Playwright test passes (upload → processed → correct a field → validation updates); I send you screenshots.

### M7 · Evaluation (½ day, mostly background run)
- `eval/run.py` → `EVAL_REPORT.md`: per-field accuracy, line-item P/R/F1, validation-rule P/R on planted errors, p50/p95 s/page split by text layer vs OCR, success/failure rate by file type, 1,000-page throughput, LLM cost per page.
- Public sample (SROIE or FATURA) **only after you approve the download**.
- **Done when:** the report is generated from one command and every number traces to a file in `eval/results/`.

### M8 · Write-up (½ day)
- README (one-command setup, architecture diagram, why FastAPI over NestJS, trade-offs, known limits), finished `PROMPTS.md`, AI-use disclosure, final check against the brief.
- **You:** record the walkthrough video (I'll write a 5-minute script for it).

**Cut list (unchanged from your doc):** SSE → polling; Playwright → manual screenshot script; cross-verification → PDF↔Excel only. **Never cut:** evidence grounding, the eval report, failure handling.

## 5. Repo layout

```
backend/   app/{api,core,db,parsers,ocr,segment,extract,validate,search,workers}
           alembic/  tests/
frontend/  Next.js app + e2e/
eval/      generator/ run.py results/
docker-compose.yml  Makefile  .env.example
README.md  PROMPTS.md  DECISIONS.md  EVAL_REPORT.md
```

## 6. Risks and how they're handled

| Risk | Mitigation |
|------|-----------|
| Docker on Windows is slow on mounted volumes | Code is baked into images; volumes only for data. |
| LLM cost/time on the 1,000-page run | Text-layer pages skip OCR; Haiku for classification; per-run cost reported. I'll estimate cost before running and ask. |
| PC sleeps or reboots while you're away | Keep-awake during runs; Celery `acks_late` so jobs resume; every milestone committed. |
| OCR accuracy on noisy scans | Measured and reported honestly per degradation level, not hidden. |

## 7. Questions for you

1. Which LLM provider is your API key for (Claude assumed)?
2. GitHub repo: yes (give me the name) or local-only?
3. Deadline: what date is day 5?
