// Records the walkthrough video by driving the real UI (backend on :8000 with Groq, frontend on :3000).
// node demo/record-demo.js <demo-files-dir> <out-dir> <report-html>
const { chromium } = require("@playwright/test");
const fs = require("fs");
const path = require("path");

const [filesDir, outDir, reportHtml] = process.argv.slice(2);
const UI = "http://localhost:3000";
const API = "http://localhost:8000";
const KEY = { "X-API-Key": "dev-key" };
const W = 1440, H = 900;
const marks = [];
let t0;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const mark = (name) => marks.push({ name, t: (Date.now() - t0) / 1000 });

async function caption(page, text, sub = "") {
  await page.evaluate(([text, sub]) => {
    let el = document.getElementById("__cap");
    if (!el) {
      el = document.createElement("div");
      el.id = "__cap";
      el.style.cssText =
        "position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:99999;max-width:1100px;" +
        "background:rgba(15,23,42,.92);color:#fff;padding:12px 20px;border-radius:10px;font:600 18px system-ui;" +
        "box-shadow:0 8px 30px rgba(0,0,0,.35);text-align:center;pointer-events:none";
      document.body.appendChild(el);
    }
    el.innerHTML = text + (sub ? `<div style="font:400 14px system-ui;opacity:.85;margin-top:4px">${sub}</div>` : "");
  }, [text, sub]);
}

async function docs() {
  const r = await fetch(`${API}/documents`, { headers: KEY });
  return r.json();
}

async function openDoc(page, filename) {
  await page.goto(UI + "/");
  await page.getByRole("link", { name: filename, exact: true }).click();
  await page.waitForSelector("text=Pages", { timeout: 20000 }).catch(() => {});
  await sleep(1500);
}

async function clickField(page, field, wait = 2200) {
  await page.getByTestId(`field-${field}`).locator("td").first().click();
  await sleep(wait);
}

(async () => {
  const browser = await chromium.launch({ headless: true, channel: "chrome" });
  const ctx = await browser.newContext({
    viewport: { width: W, height: H },
    recordVideo: { dir: outDir, size: { width: W, height: H } },
  });
  const page = await ctx.newPage();
  t0 = Date.now();

  // 1. Intro
  await page.goto(UI + "/");
  await caption(page, "AI Document Intelligence for invoices",
    "Next.js UI · FastAPI · background workers · PostgreSQL + pgvector · Groq LLM (openai/gpt-oss-120b)");
  await sleep(4500);

  // 2. Upload everything at once
  await page.goto(UI + "/upload");
  await caption(page, "Upload: 13 files at once, every supported type",
    "text PDFs · 12-invoice merged PDF · scanned TIFF · PNG · phone-photo JPG · XLSX · CSV · encrypted, truncated and fake PDFs");
  await sleep(3000);
  const files = fs.readdirSync(filesDir).map((f) => path.join(filesDir, f));
  await page.getByTestId("file-input").setInputFiles(files);
  await sleep(6000);
  await caption(page, "Per-file progress: upload → parse (text layer or OCR) → AI extraction",
    "The fake PDF (a PNG renamed .pdf) is rejected on upload: UNSUPPORTED. Encrypted and truncated PDFs fail with typed errors; the rest keep going.");
  await sleep(9000);

  // 3. Wait for processing (time-lapsed in the final cut)
  mark("wait_start");
  await caption(page, "⏩ Time-lapse: waiting for AI extraction",
    "Groq free tier allows 8,000 tokens/minute, so 20+ LLM calls queue up; the job runner retries rate limits with backoff");
  for (let i = 0; i < 240; i++) {
    const ds = await docs();
    if (ds.length && ds.every((d) => !["queued", "processing"].includes(d.status))) break;
    await sleep(5000);
  }
  await sleep(2000);
  mark("wait_end");
  await caption(page, "All files settled", "Accepted files processed; broken ones failed cleanly without stopping the batch");
  await sleep(4000);

  // 4. Documents overview
  await page.goto(UI + "/");
  await caption(page, "Documents: status, page count and invoices found per file",
    "Failed files show their error code. Invoices with any issue are routed to review.");
  await sleep(6000);

  // 5. Multi-invoice PDF: segmentation + evidence grounding
  await openDoc(page, "batch_12_invoices.pdf");
  await caption(page, "One PDF, 12 invoices: automatically split into separate records",
    "No 'Page 1 of N' markers in this file: boundaries come from invoice-number changes + an LLM classifier for ambiguous pages");
  await sleep(5000);
  const twoPage = page.locator("button", { hasText: "p.4–5" }).first();
  if (await twoPage.count()) {
    await twoPage.click();
    await caption(page, "Invoice spanning pages 4–5 kept together", "");
    await sleep(3500);
  }
  await caption(page, "Click a field → jump to its evidence on the page",
    "The model must quote verbatim evidence; code verifies the quote is in the document, otherwise the value is discarded (no invented values)");
  for (const f of ["invoice_number", "supplier_name", "invoice_date", "total"]) await clickField(page, f, 2600);
  await page.getByRole("heading", { name: "Line items" }).scrollIntoViewIfNeeded();
  await caption(page, "Line items extracted with quantities, unit prices and amounts", "");
  await sleep(4000);

  // 6. Scanned TIFF (OCR)
  await openDoc(page, "inv0051.tiff");
  await caption(page, "Scanned multi-page TIFF with heavy noise → OCR",
    "OpenCV deskew + denoise, RapidOCR (PaddleOCR models on ONNX); page OCR confidence shown top right");
  await sleep(4500);
  await clickField(page, "total", 3500);

  // 7. Phone photo JPG
  await openDoc(page, "inv0046_phone_photo.jpg");
  await caption(page, "JPG photo of an invoice → OCR → same extraction pipeline", "");
  await clickField(page, "invoice_number", 3500);

  // 8. Validation + manual correction + audit
  await openDoc(page, "inv0003.pdf");
  await caption(page, "Validation: subtotal + tax ≠ total → flagged for manual review",
    "Exact decimal arithmetic, ±0.01 tolerance; also line math, lines vs subtotal, dates, currency, missing fields, low confidence");
  await clickField(page, "total", 4500);
  const sub = await page.getByTestId("input-subtotal").inputValue();
  const tax = await page.getByTestId("input-tax").inputValue();
  const num = (s) => Number(String(s).replace(/[^0-9.\-]/g, "")) || 0;
  const fixed = (num(sub) + num(tax)).toFixed(2);
  await caption(page, `Reviewer corrects the total to ${fixed} and saves`, "The server re-runs every validation rule on save");
  await page.getByTestId("input-total").fill(fixed);
  await sleep(1500);
  await page.getByTestId("save").click();
  await sleep(4000);
  await clickField(page, "total", 300);
  await caption(page, "Re-validated: subtotal + tax = total now, but a new flag appears",
    "The AP Excel export still lists this invoice at the old total → PDF ↔ Excel mismatch is flagged on both records");
  await sleep(6500);
  await caption(page, "Reviewer checks the source and approves", "Approval is explicit and audited; editing an approved record sends it back to review");
  await page.getByTestId("approve").click();
  await sleep(3500);
  await page.getByRole("button", { name: /audit trail/ }).click();
  await page.getByRole("button", { name: /audit trail/ }).scrollIntoViewIfNeeded();
  await caption(page, "Audit trail: every correction logged with old value, new value, user and time", "");
  await sleep(5000);

  // 9. PDF ↔ Excel cross-verification
  await openDoc(page, "inv0002.pdf");
  await caption(page, "PDF ↔ Excel cross-verification",
    "The same invoice appears in ap_export.xlsx with a different amount → mismatch flagged on both records");
  await sleep(6500);
  await openDoc(page, "ap_export.xlsx");
  await caption(page, "XLSX export: 15 invoices parsed from rows, evidence = sheet row",
    "Columns mapped by synonyms (LLM fallback only for ambiguous headers)");
  await clickField(page, "total", 4500);

  // 10. PDF ↔ PDF duplicate / cross-check
  // The duplicate flag lands on whichever copy finished second, so ask the API which one that is.
  let dupName = "inv0001_dup.pdf";
  for (const d of await docs()) {
    if (!["inv0001.pdf", "inv0001_dup.pdf"].includes(d.filename)) continue;
    const r = await (await fetch(`${API}/documents/${d.id}/results`, { headers: KEY })).json();
    if (r.invoices.some((i) => i.validation_errors.some((e) => e.rule === "duplicate_invoice"))) dupName = d.filename;
  }
  await openDoc(page, dupName);
  await caption(page, "PDF ↔ PDF: the same invoice sent twice → duplicate flagged",
    "Copies are compared field by field (differences would be flagged on both); this one also matches its Excel row");
  await sleep(6500);

  // 11. CSV
  await openDoc(page, "ledger.csv");
  await caption(page, "CSV ledger: encoding and delimiter detected, 5 invoices", "");
  await sleep(4000);

  // 12. Failed job + retry
  await openDoc(page, "truncated.pdf");
  await caption(page, "Corrupted file: typed error (CORRUPT), job marked failed, Retry button reprocesses",
    "Transient errors (LLM timeout / rate limit) retry with exponential backoff, then go to a dead-letter state");
  await sleep(5500);

  // 13. Review queue
  await page.goto(UI + "/review");
  await caption(page, "Review queue: every record needing a human, lowest confidence first", "");
  await sleep(3500);
  await page.mouse.wheel(0, 700);
  await sleep(3500);

  // 14. Search
  await page.goto(UI + "/search");
  await caption(page, "Search: hybrid keyword + semantic (pgvector) with reciprocal-rank fusion", "");
  await page.getByTestId("search-input").fill("cloud hosting services");
  await page.getByRole("button", { name: "Search" }).click();
  await sleep(5000);
  await caption(page, "Keyword filters: amount range and review status", "");
  await page.getByPlaceholder("Min total").fill("1000");
  await page.locator("select").selectOption("needs_review");
  await page.getByRole("button", { name: "Search" }).click();
  await sleep(5000);
  const anyNumber = (await docs()).length ? null : null;
  void anyNumber;
  await page.getByRole("button", { name: "Clear" }).click();
  await page.getByTestId("search-input").fill("INV-01266");
  await page.getByRole("button", { name: "Search" }).click();
  await caption(page, "Exact invoice-number lookup ranks first", "");
  await sleep(4500);

  // 15. API
  await page.goto(API + "/docs");
  await caption(page, "REST API (OpenAPI docs): upload, status, results, search, corrections, failed-job retry", "");
  await sleep(6000);

  // 16. Evaluation report
  await page.goto("file:///" + reportHtml.replace(/\\/g, "/"));
  await caption(page, "Evaluation report: measured on a labeled synthetic dataset (625 invoices)",
    "accuracy per field and per source, hallucination rate, validation precision/recall, speed, success/failure rate");
  await sleep(5000);
  for (const anchor of ["3-segmentation-multi-invoice-pdfs", "6-success-and-failure-by-file-type", "7-1-000-page-pdf"]) {
    await page.evaluate((a) => document.getElementById(a)?.scrollIntoView({ behavior: "smooth" }), anchor);
    await caption(page, anchor.startsWith("7") ? "1,000-page PDF: 535 invoices found, processed in ~2 minutes" : "Evaluation report", "");
    await sleep(5000);
  }

  await caption(page, "Thanks for watching", "docker compose up · README has setup, architecture and design decisions");
  await sleep(3500);
  mark("end");
  const video = page.video();
  await ctx.close();
  await browser.close();
  const src = await video.path();
  fs.writeFileSync(path.join(outDir, "marks.json"), JSON.stringify({ video: src, marks }, null, 2));
  console.log(JSON.stringify({ video: src, marks }));
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
