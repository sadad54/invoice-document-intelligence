# Invoice Document Intelligence

Ingests invoices as **PDFs (text or scanned), PNG/JPEG, multi-page TIFF, XLSX/XLS and CSV**. It splits multi-invoice files into individual invoices, extracts the fields with an LLM, **checks every value against the source text**, validates the arithmetic and cross-checks PDF copies against spreadsheet copies. Results land in PostgreSQL, searchable by keyword, meaning and filters, with a review UI for anything the system can't vouch for.

| Deliverable | Where |
|---|---|
| Source code | `backend/` (FastAPI, Celery, PostgreSQL + pgvector), `frontend/` (Next.js) |
| Setup | [Running it](#running-it) |
| API docs | `http://localhost:8000/docs` (OpenAPI, generated) and [API](#api) |
| Architecture & trade-offs | [Architecture](#architecture), [Design decisions](#design-decisions-and-trade-offs) |
| Tests | `backend/tests/` (74 backend tests + a Playwright end-to-end test, real Postgres, no network; results in [`docs/test-results.txt`](docs/test-results.txt)), `frontend/tests/` (Playwright) |
| Evaluation with measured metrics | [`EVAL_REPORT.md`](EVAL_REPORT.md), reproducible via `eval/` |
| Recorded walkthrough | [`docs/demo/walkthrough.mp4`](docs/demo/walkthrough.mp4): 3.5 min, live Groq extraction, captioned. Recorded by `frontend/demo/record-demo.js` driving the real UI |
| Prompts & AI-use disclosure | [`PROMPTS.md`](PROMPTS.md) |

---

## Running it

### Option A: Docker (one command)

```bash
cp .env.example .env          # put your GROQ_API_KEY in it (free at console.groq.com)
docker compose up --build
```

UI at **http://localhost:3000**, API docs at **http://localhost:8000/docs**. Services: `api`, `worker-ocr`, `worker-llm`, `postgres` (pgvector), `redis`, `web`. Migrations run when the API starts.

**Switching LLM provider** is a config change only: set `LLM_PROVIDER=openai` or `anthropic` and the matching key in `.env`. `LLM_PROVIDER=mock` runs fully offline with the regex baseline extractor.

### Option B: without Docker (Windows/macOS/Linux)

Needs Python 3.11 with [uv](https://docs.astral.sh/uv/), and Node 20+.

```bash
cd backend
uv sync
cp ../.env.example .env        # add GROQ_API_KEY; set API_KEY=dev-key
uv run python scripts/dev.py   # embedded Postgres+pgvector, migrations, in-process job queue, API on :8000

cd ../frontend
npm install
printf 'NEXT_PUBLIC_API_URL=http://localhost:8000\nNEXT_PUBLIC_API_KEY=dev-key\n' > .env.local
npm run dev                    # http://localhost:3000
```

`scripts/dev.py` starts an embedded PostgreSQL 16 with pgvector (the `pgserver` package), so the schema, search and tests are exactly the same as under Docker. Jobs run in an in-process thread pool (`QUEUE_BACKEND=thread`) instead of Celery and Redis. The job runner, retries and recovery are identical.

### Tests and evaluation

```bash
cd backend
uv run pytest                                  # unit + API tests against a real Postgres; LLM mocked
uv run python -m eval.generator                # build the synthetic evaluation set (68 files, 625 invoices)
uv run python -m eval.run --provider groq      # or mock / openai / anthropic; add --big for the 1,000-page PDF
uv run python -m eval.report                   # regenerate EVAL_REPORT.md from eval/results/*.json

# browser end-to-end test (needs the stack running: docker compose up, or Option B)
cd ../frontend
npx playwright install chromium                # first time only
npm run test:e2e                               # upload → evidence → correct → approve → audit trail
```

---

## Architecture

```
              ┌──────────── Next.js UI ────────────┐
              │ upload · progress · viewer+editor   │
              │ review queue · hybrid search        │
              └───────────────┬─────────────────────┘
                              │ REST (X-API-Key)
┌─────────────────────────────▼──────────────────────────────┐
│ FastAPI                                                     │
│  validate type by magic bytes · size cap · SHA-256 dedupe   │
│  content-addressed file store · create Job · enqueue        │
└───────┬───────────────────────────────────────────┬────────┘
        │ Redis                                       │
┌───────▼────────┐  queue "ocr"            ┌──────────▼───────┐  queue "llm"
│ parse stage    │ ───── job done ───────▶ │ extract stage    │
│ PDF text layer │                         │ segment → LLM →  │
│  or OCR / page │                         │ ground → validate│
│ images, sheets │                         │ → cross-check →  │
└───────┬────────┘                         │ embed + index    │
        │                                  └────────┬─────────┘
        └──────────────┬────────────────────────────┘
               ┌───────▼────────────────────────────────────┐
               │ PostgreSQL 16 + pgvector                    │
               │ documents · jobs · pages · invoices ·       │
               │ line_items · validation_errors ·            │
               │ corrections (audit) · chunks (HNSW + GIN)   │
               └─────────────────────────────────────────────┘
```

### Pipeline

1. **Ingest.** The API checks the extension against the file's magic bytes (a `.pdf` that is really a PNG is rejected), enforces size and count limits, and hashes the file. A file that's already stored returns the existing document, so uploads are idempotent.
2. **Parse** (`ocr` queue). For PDFs, *each page* is routed: text-layer pages are read directly, with layout rebuilt from word boxes so table rows stay on one line. Scanned pages are rendered at 300 DPI and OCR'd with **RapidOCR** (PaddleOCR models on ONNX Runtime) after OpenCV deskew and denoise, with an adaptive-threshold retry when confidence < 0.85. Images and multi-frame TIFFs go to OCR. Spreadsheets are read with header-row detection, encoding and delimiter sniffing, and every row keeps its source row number. Progress is written per page, so the UI shows `parse 312/1000`.
3. **Segment.** In multi-invoice PDFs, rules ("Page 1 of N", invoice-number changes, continuation markers) decide most boundaries. Only pages with no signal go to a small, cheap LLM classifier.
4. **Extract** (`llm` queue). Each invoice gets one strict-JSON-schema LLM call that returns every field **as printed**, together with a **verbatim evidence snippet and a page number**. Spreadsheets skip the LLM: columns are mapped by synonym, with an LLM fallback only for ambiguous headers. Evidence there is `Sheet!row N: Header = value`.
5. **Ground.** Code checks that each evidence snippet occurs in the page text and that the value occurs inside it. If not, the value is **discarded** and flagged, so a hallucinated value cannot be stored silently.
6. **Validate.** `Decimal` arithmetic with ±0.01 tolerance: line math, lines vs. subtotal and total, subtotal + tax = total, date sanity, currency, required fields, low confidence. Then **duplicate detection** and **cross-verification**: PDF ↔ Excel/CSV copies *and* PDF ↔ PDF copies of the same invoice are compared field by field (supplier, date, currency, subtotal, tax, total). A disagreement is flagged on both records, and agreement is recorded as `cross_verified`.
7. **Index.** Text chunks and invoice summaries are embedded with `bge-small-en-v1.5` (local, 384-dim) into pgvector (HNSW), alongside a generated `tsvector` column (GIN).

### Database schema

All tables are in PostgreSQL 16, created by Alembic migrations (`backend/alembic/versions/`). Money is stored as `NUMERIC(18,2)` and compared with `Decimal`.

```mermaid
erDiagram
    documents ||--o{ jobs : "processing history"
    documents ||--o{ pages : "extracted text"
    documents ||--o{ invoices : "contains (1..n after segmentation)"
    documents ||--o{ chunks : "search index"
    invoices  ||--o{ line_items : has
    invoices  ||--o{ validation_errors : flagged
    invoices  ||--o{ corrections : "audit trail"
    invoices  |o--o{ chunks : summarised

    documents { uuid id PK
        text filename
        text file_kind "pdf | image | spreadsheet"
        char64 sha256 UK "dedupe"
        int page_count
        int pages_done "live progress"
        text status "queued|processing|completed|needs_review|failed"
        text stage
        text error_code "CORRUPT|ENCRYPTED|UNSUPPORTED|EMPTY|..." }
    jobs { uuid id PK
        uuid document_id FK
        text stage "parse | extract"
        text status "queued|running|retrying|succeeded|failed|dead"
        int attempts
        jsonb timings }
    pages { bigint id PK
        uuid document_id FK
        int page_no "UK with document_id"
        text text
        text method "text_layer | ocr | spreadsheet"
        float ocr_confidence
        jsonb meta "sheet header/rows, OCR variant" }
    invoices { uuid id PK
        uuid document_id FK
        int page_start
        int page_end
        text invoice_number_norm "IX with supplier_norm"
        text supplier_norm
        date invoice_date
        char3 currency
        numeric subtotal
        numeric tax
        numeric total
        jsonb fields "value, normalized, confidence, evidence{text,page}, grounded"
        text review_status "ok|needs_review|corrected|approved"
        float min_confidence }
    line_items { bigint id PK
        uuid invoice_id FK
        text description
        numeric quantity
        numeric unit_price
        numeric amount
        jsonb evidence }
    validation_errors { bigint id PK
        uuid invoice_id FK
        text rule
        text severity "error|warning|info"
        text field
        jsonb details }
    corrections { bigint id PK
        uuid invoice_id FK
        text field
        jsonb old_value
        jsonb new_value
        text user }
    chunks { bigint id PK
        uuid document_id FK
        uuid invoice_id FK
        vector384 embedding "HNSW cosine"
        tsvector tsv "generated, GIN" }
```

Typed columns hold everything that is filtered, sorted or compared (number, supplier, date, amounts, status), so those queries use indexes. The full per-field detail (raw value as printed, evidence, confidence, grounding result) is in `invoices.fields` (JSONB), so the API can return it without joins.

### Reliability

- Every stage is a **Job** row with attempts, timings and a typed error code: `CORRUPT`, `ENCRYPTED`, `UNSUPPORTED`, `EMPTY`, `TOO_LARGE`, `OCR_FAILED`, `LLM_TIMEOUT`, `LLM_ERROR`, `LLM_NOT_CONFIGURED`.
- Transient errors (LLM timeout or 5xx, rate limits) **retry with exponential backoff**. After `JOB_MAX_ATTEMPTS` the job moves to **`dead`** (dead-letter), and can be re-run with `POST /jobs/{id}/retry`. Permanent errors (a corrupt file) fail immediately, with no pointless retries.
- Celery runs with `acks_late` and prefetch 1, so a killed worker's job is redelivered. Thread mode recovers interrupted jobs at startup.
- Extraction replaces an invoice's previous results in one transaction, so a retry never duplicates records.

### Performance

- Pages are parsed by a bounded worker pool. A 1,000-page PDF streams page by page with **flat memory**, because pages are rendered, OCR'd and released one batch at a time.
- One shared ONNX OCR session per process, with the detection input capped at a 1,600 px long side. ONNX already uses every core within one inference. Parallel sessions on 300-DPI pages ran out of memory on an 8 GB machine, so the cap and the shared session are deliberate.
- Invoices are extracted concurrently (`EXTRACT_WORKERS`). The OCR and LLM queues scale independently (`docker compose up --scale worker-llm=4`).
- Measured throughput is in `EVAL_REPORT.md`.

### Security

- API key auth (`X-API-Key`, constant-time compare). CORS is restricted to the configured origin.
- Uploads: allowlisted types verified by magic bytes, size cap enforced while streaming, sanitised filenames, content-addressed storage (no user-controlled paths), decompression-bomb guard for images, and encrypted Office files detected.
- Parameterised SQL throughout (SQLAlchemy). Search snippets are escaped except for the highlight tags.
- LLM output is treated as untrusted: schema-validated, then grounded against the source.
- Containers run as non-root. Secrets live only in `.env`, which git ignores.
- *Demo trade-off:* the UI sends the API key from the browser. In production the UI would sit behind SSO and a server-side session.

---

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/documents` | Upload one or more files (multipart `files`). Returns a result per file: accepted / duplicate / rejected with error code. |
| `GET` | `/documents` | List documents with status and invoice counts |
| `GET` | `/documents/{id}/status` | Status, stage, pages done, jobs, progress 0–1 |
| `GET` | `/documents/{id}/results` | Extracted invoices with fields, evidence, confidence, line items, validation errors, audit trail |
| `GET` | `/documents/{id}/pages` | Per-page text, method (text layer / OCR / sheet), OCR confidence |
| `GET` | `/documents/{id}/file` | Original file |
| `GET` | `/documents/{id}/pages/{n}/image` | Rendered PDF page with the evidence highlighted |
| `GET` / `PATCH` | `/invoices/{id}` | Read or correct an invoice, then re-validate. Logged to the audit trail; `approve: true` approves. |
| `POST` | `/jobs/{id}/retry` | Re-run a failed or dead job |
| `GET` | `/review-queue` | Invoices needing review, lowest confidence first |
| `GET` | `/search` | `q` (hybrid keyword + vector, RRF) plus filters: `supplier`, `from`, `to`, `min_total`, `max_total`, `currency`, `status` |
| `GET` | `/stats` · `/health` | Dashboard counts · DB, queue and LLM configuration status |

---

## Design decisions and trade-offs

| Decision | Why | Trade-off accepted |
|---|---|---|
| **FastAPI rather than NestJS** | The heavy lifting (OCR, PDF, pandas, embeddings) is in Python. One language and one process model means no cross-service hop on every page. | Two languages across the stack (Python + TypeScript UI) |
| **Grounding as code, not prompt** | "Don't invent values" has to be *enforced*, and enforcement needs a check the model can't talk its way past. | A correct value with a sloppy quote gets nulled and sent to review. The system misses a value rather than inventing one. |
| **Model returns values as printed; Python normalises** | Date order and EU number formats become deterministic and testable instead of hidden model guesses | Normaliser has to handle formats explicitly |
| **Segment before extract** | A 1,000-page PDF is many invoices. Rules first keep LLM calls to one per invoice plus a few boundary checks. | Unusual layouts with no boundary signal rely on the classifier |
| **One Postgres for records, vectors and full-text** | Hybrid search with filters in a single query, one transaction, no sync job | pgvector at hundreds of millions of rows would need partitioning |
| **Celery + Redis with two queues** | Retries, `acks_late`, and separate scaling for CPU-bound OCR and I/O-bound LLM calls | One more moving part than an in-process pool (still offered for local runs) |
| **RapidOCR (ONNX) over Tesseract** | pip-installable, no system packages; strong on noisy scans in testing | Larger model download on first run (~15 MB) |
| **Groq default, OpenAI/Anthropic drop-in** | Free tier, strict JSON-schema output; reviewers can switch with their own key | Free-tier daily token limits cap large evaluation runs |
| **Synthetic evaluation set** | Exact ground truth, including *planted* errors, so validation precision and recall can be measured | Doesn't capture real-world supplier diversity. Stated in the report. |
| **Polling, not WebSockets, for progress** | Simple, survives proxies, and is enough at 1 s granularity | Slightly more requests |

### Known limitations

- Handwritten invoices and rotated tables aren't specifically handled (deskew corrects small angles only).
- Evidence boxes on the page image are drawn for text-layer PDFs. For OCR pages the matching line is highlighted in the extracted-text view instead.
- Duplicate detection uses normalised supplier + invoice number + total. Same-number invoices from *different* suppliers are correctly not flagged.

## Repository layout

```
backend/
  app/api          routes, schemas, auth
  app/parsers      type detection, PDF (per-page routing), image/TIFF, spreadsheet
  app/ocr          preprocessing (deskew/denoise/binarise), RapidOCR engine
  app/segment      multi-invoice boundary detection
  app/extract      prompts, LLM clients, grounding, normalisation, spreadsheet mapping
  app/validate     business rules
  app/pipeline     stages, persistence, cross-checks, indexing, corrections
  app/workers      job runner (retries, dead-letter), queue, Celery app
  app/search       embeddings, hybrid search (RRF)
  alembic/         migrations
  eval/            dataset generator, runner, report
  tests/
frontend/          Next.js app (App Router, React Query, Tailwind)
docs/              plan, walkthrough script
```
