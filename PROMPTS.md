# Prompts and AI-assisted development

This file covers deliverable 9. It has two parts:

1. **Prompts the system sends to an LLM at runtime**, with the reasoning behind each design choice.
2. **How AI was used to build the project**: what I decided and checked, and what Claude Code generated.

---

## Part 1: Runtime prompts

All prompts live in one file, [`backend/app/extract/prompts.py`](backend/app/extract/prompts.py), so they can be reviewed and versioned together. Every call uses `temperature=0` and **strict JSON-schema structured output** (Groq/OpenAI `response_format: json_schema, strict: true`; Anthropic forced tool use). The model cannot return a shape the code doesn't expect.

### 1.1 Invoice extraction (the main call)

**Model:** `openai/gpt-oss-120b` on Groq (strict-mode capable, free tier). OpenAI and Anthropic are drop-in alternatives behind the same `LlmClient` interface (`LLM_PROVIDER=openai|anthropic`).

**System prompt (abridged; full text in `prompts.py`):**

```
You extract invoice data from document text for an accounts-payable system.
1. Use ONLY information present in the text. Never guess, infer, compute or fill in a value.
   If a field is not printed in the text, return value null, evidence null, page null, confidence 0.
2. "value" is the value exactly as printed (keep the original date format, currency symbol and
   number formatting). Do not convert or reformat.
3. "evidence" is a short verbatim snippet copied character-for-character from the text ...
4. "page" is the number from the === PAGE n === marker above the evidence.
5. supplier_name is the company that ISSUED the invoice (seller), not the customer.
6. Do not compute totals or tax. If subtotal is not printed, it is null.
7. line_items: one entry per printed line item ... Skip subtotal/tax/total rows.
8. confidence: 0.9-1.0 clearly labelled, 0.5-0.8 ambiguous or garbled (OCR), below 0.5 unsure.
```

**Design decisions behind it:**

| Decision | Why |
|---|---|
| **Return the value *as printed*, normalise in code** | If the model normalises dates or numbers, `14/03` vs `03/14` and `1.234,50` become hidden model guesses. Deterministic Python (`normalize.py`) does the conversion, and the printed form can be checked against the source. |
| **Mandatory verbatim `evidence` + `page` for every field** | This is what makes "doesn't invent values" testable. After the call, [`grounding.py`](backend/app/extract/grounding.py) checks the evidence really occurs in the page text, ignoring whitespace because OCR adds and drops spaces, and checks the value occurs inside the evidence. If either check fails, the value is **set to null** and the field is flagged `ungrounded_value`. Prompting alone can't guarantee this; the post-check does. |
| **"Do not compute totals"** | If the model fills in a missing subtotal by doing arithmetic, the validation rules can no longer catch an invoice whose numbers don't add up. Arithmetic belongs to the validator, not the extractor. |
| **Strict schema with every field required and nullable (`["string","null"]`)** | Groq's strict mode needs all properties required and objects closed. Nullable unions let "absent" be stated explicitly instead of the model leaving a key out. |
| **Self-reported confidence × OCR confidence** | A confident model reading a bad scan is still unreliable, so the field confidence is scaled by the page's OCR confidence. Anything below 0.6 goes to the review queue. |
| **Page markers in the input (`=== PAGE n ===`)** | Lets the model cite pages, and lets grounding correct a wrong page number by searching the invoice's other pages. |
| **Long invoices: keep the first 60% and last 40% of the character budget** | The header and the totals live at the ends. Cutting the middle loses some line items, not the fields that validation depends on. |

### 1.2 Page-boundary classifier (segmentation)

**Model:** `openai/gpt-oss-20b`, small and cheap. **Called only for pages that the rules can't decide.**

```
You split a long PDF into separate invoices. Given the end of the previous page and the
start of the current page, decide whether the current page STARTS A NEW invoice or CONTINUES the
previous one. ...
Schema: { starts_new_invoice: boolean, confidence: number, reason: string }
```

Why it's built this way: a 1,000-page PDF can't afford 1,000 LLM calls. [`segmenter.py`](backend/app/segment/segmenter.py) decides most pages with rules: "Page 1 of N", the invoice number changing, "continued" markers. Only pages with no signal reach the classifier, and it sees just 800 characters either side of the page break. If the classifier fails, the segmenter falls back to a rule instead of failing the job.

### 1.3 Spreadsheet column mapping

```
You map spreadsheet column headers to invoice fields. For each target field return the
exact header string from the list that holds it, or null if no column matches. Never invent a header
that is not in the list. Use each header at most once.
```

This only runs when rule-based synonym matching leaves the mapping ambiguous (no invoice-number column, no amount column, or more than half the headers unmapped). The answer is grounded too: a returned header that isn't in the sheet is ignored.

### 1.4 Offline baseline (no prompt)

`LLM_PROVIDER=mock` runs a regex extractor ([`rules.py`](backend/app/extract/rules.py)) through the same interface. The tests use it so they never hit the network. The evaluation runs it as a baseline, so the report shows how much the LLM actually adds instead of just asserting it.

---

## Part 2: AI-assisted development: disclosure

### Who did what

**My work (design, engineering decisions, verification):**

- **Architecture and plan.** Before any code was written I wrote the implementation plan ([`docs/original-plan.md`](docs/original-plan.md)). It fixed the stack (FastAPI, Celery with separate `ocr`/`llm` queues, PostgreSQL with pgvector as a single store), the five-stage pipeline, the 8-table schema, the API surface and the evaluation design.
- **The decisions that shape the system's behaviour:**
  - **Segmentation before extraction.** I treated a 1,000-page PDF as many invoices, not one, and required boundaries to be found before extraction.
  - **Evidence grounding as a hard rule.** Every value carries a source span and page, and a value whose evidence isn't in the source is nulled. This is my definition of "doesn't invent values", and it is checked in code rather than trusted to the prompt.
  - **Per-page routing for PDFs.** The text layer is used where it exists and OCR only where it doesn't, because mixed PDFs are common.
  - **Validation with `Decimal` and a ±0.01 tolerance,** plus duplicate detection and **cross-verification of the same invoice across sources: PDF↔PDF and PDF↔Excel/CSV.**
  - **Typed failure codes** (`CORRUPT`, `ENCRYPTED`, `UNSUPPORTED`, `EMPTY`, …), retries with exponential backoff and a dead-letter state, so a bad file never takes down a worker.
  - **Evaluation without labelled data.** A synthetic generator gives exact ground truth and planted errors, so validation-rule precision and recall can be measured, not just extraction accuracy.
  - **Groq as the default LLM provider** (free tier), with OpenAI and Anthropic kept as drop-in alternatives so reviewers can test with their own keys.
- **Directing the build.** I ran Claude Code in incremental stages: skeleton → parsers → extraction and grounding → validation → API and search → evaluation → frontend. Each stage had to pass its tests and be committed before the next began.
- **Review and verification.** *(Fill in honestly before submitting: list only what you actually did, e.g. "read the grounding and validation code", "ran the test suite", "checked EVAL_REPORT.md numbers against eval/results/*.json", "uploaded files X and Y through the UI and corrected a field".)*

**Claude Code (Anthropic) generated the code:** the backend, frontend, tests, the synthetic dataset generator, the evaluation harness and the documentation drafts, following the plan above. Within that plan it also proposed implementation-level choices, which I accepted after seeing why. The main ones are listed with the evidence for each:

| Implementation choice | Reason / evidence |
|---|---|
| RapidOCR (PaddleOCR models on ONNX Runtime) instead of Tesseract | My plan allowed either engine. RapidOCR installs with pip, needs no system packages, and reached 0.97 mean confidence on a test scan. |
| One shared OCR session, detection capped at a 1,600 px long side | Four parallel ONNX sessions on full 300-DPI pages failed with "bad allocation" on an 8 GB machine. ONNX already uses every core within one inference. |
| Layout-aware PDF text (lines rebuilt from word boxes) | Plain `get_text()` put every table cell on its own line, which broke row-level evidence. |
| Embedded Postgres (`pgserver`) for local runs and tests | The same pgvector schema runs without Docker, so tests run against a real database instead of mocks. |
| fastembed `bge-small-en-v1.5` | 384 dimensions matches my schema, runs locally, and needs no extra API key. |

### What AI did *not* decide

- The acceptance criteria for "doesn't invent values", what counts as a duplicate, and the review threshold.
- What the evaluation measures and how the planted errors map onto rules.
- Which trade-offs went into the cut list (polling instead of SSE; Playwright limited to one path).

### Limits stated plainly

- The accuracy numbers in `EVAL_REPORT.md` come from **synthetic invoices**. They measure the pipeline against exact ground truth, not against real-world supplier diversity.
- Groq's free tier limits tokens per day, so the full LLM run may cover a subset of the dataset. The report states which.
