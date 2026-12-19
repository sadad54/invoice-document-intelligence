"""Run the full system (API + pipeline + real Postgres) over the synthetic dataset and score it.

    uv run python -m eval.run --provider groq          # LLM run (needs GROQ_API_KEY)
    uv run python -m eval.run --provider mock          # rule-based baseline
    uv run python -m eval.run --provider mock --big    # + the 1,000-page throughput run
    uv run python -m eval.report                        # write EVAL_REPORT.md from all saved runs

Each run uses a fresh database, uploads every file through the HTTP API, waits for processing, then
compares stored results with manifest.json. Raw per-invoice comparisons are kept in eval/results/.
"""

import argparse
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FIELDS = ["invoice_number", "invoice_date", "due_date", "supplier_name", "buyer_name", "currency", "subtotal",
          "tax", "total"]
FAMILIES = {
    "wrong_total": {"total_math", "lines_vs_subtotal", "lines_vs_total"},
    "line_math": {"line_math"},
    "missing_number": {"required_missing"},
    "missing_date": {"required_missing"},
    "duplicate": {"duplicate_invoice"},
    "cross_mismatch": {"cross_source_mismatch"},
}
ALL_RULES = set().union(*FAMILIES.values())
RULE_TO_PLANT = {"total_math": "wrong_total", "lines_vs_subtotal": "wrong_total", "lines_vs_total": "wrong_total",
                 "line_math": "line_math", "required_missing": "missing", "duplicate_invoice": "duplicate",
                 "cross_source_mismatch": "cross_mismatch"}


def quiet_logs() -> None:
    import logging

    for name in ("httpx", "httpx2", "pgserver", "app.workers.runner"):
        logging.getLogger(name).setLevel(logging.WARNING)


def setup_env(provider: str, db_name: str) -> None:
    from scripts.localdb import start

    data = ROOT / "data"
    data.mkdir(exist_ok=True)
    pg_dir = data / "pg-eval"
    url = start(pg_dir, db_name)
    os.environ.update({
        "DATABASE_URL": url, "QUEUE_BACKEND": "sync", "LLM_PROVIDER": provider,
        "STORAGE_DIR": str(data / f"eval-files-{provider}"), "API_KEY": "",
    })


def reset_db() -> None:
    from sqlalchemy import text

    from app.db.models import Base
    from app.db.session import get_engine

    eng = get_engine()
    with eng.begin() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)


# --- comparison helpers ---------------------------------------------------------------------------

def truth_value(t: dict, name: str, kind: str):
    if kind in ("xlsx", "csv") and name in ("subtotal", "due_date"):
        return None  # not present in the export layout
    if name == "total":
        return t.get("printed_total") or t["total"]
    return t.get(name)


def field_correct(name: str, truth, got) -> bool:
    from rapidfuzz import fuzz

    from app.extract.normalize import norm_invoice_number, norm_supplier

    if truth is None:
        return got is None
    if got is None:
        return False
    if name in ("subtotal", "tax", "total"):
        return abs(Decimal(str(truth)) - Decimal(str(got))) <= Decimal("0.01")
    if name == "invoice_number":
        return norm_invoice_number(truth) == norm_invoice_number(got)
    if name == "supplier_name":
        return norm_supplier(truth) == norm_supplier(got) or fuzz.ratio(truth.lower(), got.lower()) >= 90
    if name == "buyer_name":
        return fuzz.ratio(truth.lower(), got.lower()) >= 90
    return str(truth).strip().upper() == str(got).strip().upper()


def match_lines(truth_lines: list[dict], got_lines: list[dict]) -> tuple[int, int, int]:
    from rapidfuzz import fuzz

    used, tp = set(), 0
    for t in truth_lines:
        for j, g in enumerate(got_lines):
            if j in used or g["amount"] is None:
                continue
            if abs(Decimal(t["amount"]) - Decimal(str(g["amount"]))) <= Decimal("0.01") and \
                    fuzz.ratio((t["description"] or "").lower(), (g["description"] or "").lower()) >= 80:
                used.add(j)
                tp += 1
                break
    return tp, len(got_lines), len(truth_lines)


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    k = (len(values) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


# --- main -----------------------------------------------------------------------------------------

def run(data_dir: Path, provider: str, include_big: bool, limit_kinds: set[str] | None,
        max_text_pdfs: int | None = None) -> dict:
    setup_env(provider, f"docintel_eval_{provider}")
    reset_db()
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app.db.models import Job, Page
    from app.db.session import session_scope
    from app.main import app

    manifest = json.loads((data_dir / "manifest.json").read_text())
    files = [f for f in manifest["files"] if include_big or f["kind"] != "big_pdf"]
    if limit_kinds:
        files = [f for f in files if f["kind"] in limit_kinds]
    if max_text_pdfs is not None:
        # LLM free tiers cap requests per day: keep the first N text PDFs (+ their re-sent duplicates).
        def keep(f):
            if f["kind"] != "text_pdf":
                return True
            num = int("".join(ch for ch in Path(f["file"]).stem.split("_")[0] if ch.isdigit()) or 0)
            return num <= max_text_pdfs
        files = [f for f in files if keep(f)]
    # Upload order matters for duplicate detection: originals before re-sent copies, PDFs before exports.
    order = {"text_pdf": 0, "scan_light": 1, "scan_heavy": 1, "batch_pdf": 2, "xlsx": 3, "csv": 3, "broken": 4,
             "big_pdf": 5}
    files.sort(key=lambda f: (order[f["kind"]], "duplicates/" in f["file"], f["file"]))

    quiet_logs()
    client = TestClient(app)
    docs: dict[str, dict] = {}
    t_all = time.perf_counter()
    for f in files:
        data = (data_dir / f["file"]).read_bytes()
        t0 = time.perf_counter()
        r = client.post("/documents", files=[("files", (Path(f["file"]).name, data))]).json()[0]
        wall = time.perf_counter() - t0
        docs[f["file"]] = {"upload": r, "wall_s": wall}
        print(f"  {f['file']:<45} {wall:7.2f}s  {r.get('error_code') or ''}", flush=True)
    total_wall = time.perf_counter() - t_all

    # Collect final state (cross-checks can update earlier records, so read everything at the end).
    per_invoice, handling, kinds_seen = [], [], defaultdict(lambda: {"files": 0, "ok": 0})
    seg = {"tp": 0, "fp": 0, "fn": 0, "exact": 0, "truth": 0}
    tokens = {"input": 0, "output": 0, "calls": 0}
    extract_times = []
    big_stats = None
    for f in files:
        d = docs[f["file"]]
        up = d["upload"]
        kinds_seen[f["kind"]]["files"] += 1
        if f["expect_error"]:
            got = up.get("error_code") or (client.get(f"/documents/{up['document_id']}/status").json()
                                           ["document"]["error_code"] if up.get("document_id") else None)
            handled = got == f["expect_error"]
            handling.append({"file": f["file"], "expected": f["expect_error"], "got": got, "ok": handled})
            kinds_seen[f["kind"]]["ok"] += handled
            continue
        if not up.get("accepted"):
            handling.append({"file": f["file"], "expected": None, "got": up.get("error_code"), "ok": False})
            continue
        st = client.get(f"/documents/{up['document_id']}/status").json()
        ok = st["document"]["status"] in ("completed", "needs_review")
        kinds_seen[f["kind"]]["ok"] += ok
        for j in st["jobs"]:
            llm = (j.get("timings") or {}).get("llm") or {}
            tokens["input"] += llm.get("input_tokens", 0)
            tokens["output"] += llm.get("output_tokens", 0)
            tokens["calls"] += llm.get("calls", 0)
            if j["stage"] == "extract" and j["timings"].get("invoices"):
                extract_times.append(j["timings"]["extract_s"] / j["timings"]["invoices"])
        res = client.get(f"/documents/{up['document_id']}/results").json()
        got_invs = res["invoices"]

        if f["kind"] in ("batch_pdf", "big_pdf"):
            truth_starts = {inv["pages"][0] for inv in f["invoices"]}
            got_starts = {g["page_start"] for g in got_invs}
            seg["tp"] += len(truth_starts & got_starts)
            seg["fp"] += len(got_starts - truth_starts)
            seg["fn"] += len(truth_starts - got_starts)
            truth_ranges = {tuple(inv["pages"]) for inv in f["invoices"]}
            seg["exact"] += len(truth_ranges & {(g["page_start"], g["page_end"]) for g in got_invs})
            seg["truth"] += len(truth_ranges)
        if f["kind"] == "big_pdf":
            parse_s = sum(j["timings"].get("parse_s", 0) for j in st["jobs"])
            extract_s = sum(j["timings"].get("extract_s", 0) for j in st["jobs"])
            big_stats = {"pages": st["document"]["page_count"], "invoices_truth": len(f["invoices"]),
                         "invoices_found": len(got_invs), "wall_s": round(d["wall_s"], 1),
                         "parse_s": round(parse_s, 1), "extract_s": round(extract_s, 1),
                         "pages_per_s": round(st["document"]["page_count"] / d["wall_s"], 1)}
            continue  # the big file is for throughput and segmentation; field accuracy uses the rest

        from app.extract.normalize import norm_invoice_number

        for t in f["invoices"]:
            if f["kind"] in ("xlsx", "csv"):
                cand = [g for g in got_invs if t["invoice_number"] and
                        norm_invoice_number(g["invoice_number"]) == norm_invoice_number(t["invoice_number"])]
            else:
                cand = sorted((g for g in got_invs if g["page_start"] <= t["pages"][1] and g["page_end"] >= t["pages"][0]),
                              key=lambda g: abs(g["page_start"] - t["pages"][0]))
            g = cand[0] if cand else None
            row = {"file": f["file"], "kind": f["kind"], "invoice_id": t["invoice_id"], "matched": g is not None,
                   "planted": t["planted"], "fields": {}, "lines": [0, 0, len(t["line_items"])], "rules": []}
            if g:
                for name in FIELDS:
                    tv = truth_value(t, name, f["kind"])
                    gv = (g["fields"].get(name) or {}).get("normalized")
                    row["fields"][name] = {"truth": tv, "got": gv, "ok": field_correct(name, tv, gv),
                                           "hallucinated": tv is None and gv is not None}
                row["lines"] = list(match_lines(t["line_items"], g["line_items"]))
                row["rules"] = sorted({e["rule"] for e in g["validation_errors"] if e["severity"] == "error"})
                row["review_status"] = g["review_status"]
            per_invoice.append(row)

    # The PDF twin of an Excel record with a planted mismatch is expected to carry the mirrored error.
    mismatch_twins = {r["invoice_id"].removesuffix("_xlsx") for r in per_invoice if "cross_mismatch" in r["planted"]}
    for r in per_invoice:
        if r["invoice_id"] in mismatch_twins:
            r["planted"] = [*r["planted"], "cross_mismatch"]

    with session_scope() as s:
        pages = s.execute(select(Page.method, Page.processing_ms)).all()
        jobs = s.execute(select(Job.stage, Job.status, Job.attempts)).all()
    by_method = defaultdict(list)
    for m, ms in pages:
        if ms is not None:
            by_method[m].append(ms / 1000)

    return {
        "provider": provider, "files": len(files), "total_wall_s": round(total_wall, 1),
        "invoices": per_invoice, "handling": handling, "by_kind": dict(kinds_seen), "segmentation": seg,
        "latency_per_page_s": {m: {"n": len(v), "p50": pct(v, 0.5), "p95": pct(v, 0.95), "mean": statistics.mean(v)}
                               for m, v in by_method.items()},
        "extract_s_per_invoice": {"p50": pct(extract_times, 0.5), "p95": pct(extract_times, 0.95)},
        "tokens": tokens, "big": big_stats,
        "jobs": {"total": len(jobs), "retried": sum(1 for j in jobs if j.attempts > 1),
                 "dead": sum(1 for j in jobs if j.status == "dead"), "failed": sum(1 for j in jobs if j.status == "failed")},
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "eval" / "data"))
    ap.add_argument("--provider", default="groq", choices=["groq", "openai", "anthropic", "mock"])
    ap.add_argument("--big", action="store_true", help="include the 1,000-page PDF")
    ap.add_argument("--kinds", default="", help="comma-separated subset of file kinds")
    ap.add_argument("--max-text-pdfs", type=int, default=None, help="only text PDFs inv0001..N (quota-limited runs)")
    ap.add_argument("--tag", default="", help="suffix for the results file")
    a = ap.parse_args()
    out = run(Path(a.data), a.provider, a.big, set(filter(None, a.kinds.split(","))) or None, a.max_text_pdfs)
    dest = ROOT / "eval" / "results" / f"{a.provider}{('_' + a.tag) if a.tag else ''}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=1, default=str))
    print(f"saved {dest}")
