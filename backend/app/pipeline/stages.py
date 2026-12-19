"""The two pipeline stages. Each runs as one job: parse (ocr queue) then extract (llm queue)."""

import logging
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import delete, select, update

from app.core.config import get_settings
from app.core.errors import DocError, ErrorCode
from app.db.models import Document, Invoice, Page
from app.db.session import session_scope
from app.extract.extractor import InvoiceDraft, PageText, extract_invoice
from app.extract.llm import get_llm_client
from app.extract.sheet import extract_sheet
from app.parsers import parse_file, sniff
from app.pipeline.index import index_document
from app.pipeline.persist import revalidate, save_draft
from app.segment.segmenter import segment_pages
from app.storage import files

log = logging.getLogger(__name__)


def _progress_updater(document_id):
    last = [0.0]

    def update_progress(done: int, total: int) -> None:
        now = time.monotonic()
        if done < total and now - last[0] < 0.5:  # throttle DB writes
            return
        last[0] = now
        with session_scope() as s:
            s.execute(update(Document).where(Document.id == document_id)
                      .values(pages_done=done, page_count=total))

    return update_progress


def parse_stage(document_id) -> dict:
    with session_scope() as s:
        doc = s.get(Document, document_id)
        doc.status, doc.stage, doc.error_code, doc.error_msg = "processing", "parse", None, None
        sha, filename = doc.sha256, doc.filename
    data = files.load(sha)
    ftype = sniff(data, filename)
    t0 = time.perf_counter()
    pages = parse_file(data, ftype, _progress_updater(document_id))
    elapsed = time.perf_counter() - t0
    with session_scope() as s:
        s.execute(delete(Page).where(Page.document_id == document_id))
        s.add_all(Page(document_id=document_id, page_no=p.page_no, sheet_name=p.sheet_name, text=p.text,
                       method=p.method, ocr_confidence=p.ocr_confidence, processing_ms=p.processing_ms,
                       meta=p.meta) for p in pages)
        doc = s.get(Document, document_id)
        doc.page_count = doc.pages_done = len(pages)
    by_method: dict[str, int] = {}
    for p in pages:
        by_method[p.method] = by_method.get(p.method, 0) + 1
    return {"parse_s": round(elapsed, 3), "pages": len(pages), "pages_by_method": by_method}


def extract_stage(document_id) -> dict:
    settings = get_settings()
    with session_scope() as s:
        doc = s.get(Document, document_id)
        doc.stage = "extract"
        kind = doc.file_kind
        pages = list(s.scalars(select(Page).where(Page.document_id == document_id).order_by(Page.page_no)))
        s.expunge_all()

    llm = get_llm_client()
    t0 = time.perf_counter()
    drafts: list[InvoiceDraft] = []
    segments_info: list[dict] = []

    if kind == "spreadsheet":
        text_pages = []
        for p in pages:
            got = extract_sheet(p.page_no, p.sheet_name, p.meta, llm)
            if got is None:
                text_pages.append(p)  # form-style sheet: extract from its text instead
            else:
                drafts.extend(got)
        groups = [[p] for p in text_pages]
    else:
        segs = segment_pages([(p.page_no, p.text) for p in pages], llm)
        by_no = {p.page_no: p for p in pages}
        groups = [[by_no[n] for n in seg.pages] for seg in segs]
        segments_info = [{"pages": [seg.start, seg.end], "decisions": seg.decisions} for seg in segs]

    def run(group: list[Page]) -> InvoiceDraft:
        return extract_invoice([PageText(p.page_no, p.text, p.ocr_confidence) for p in group], llm)

    groups = [g for g in groups if any(p.text.strip() for p in g)]
    with ThreadPoolExecutor(max_workers=settings.extract_workers) as pool:
        # A failure on one invoice fails the job (and is retried); partial writes are avoided because
        # nothing is saved until every segment has been extracted.
        drafts.extend(pool.map(run, groups))
    extract_s = time.perf_counter() - t0

    with session_scope() as s:
        s.execute(delete(Invoice).where(Invoice.document_id == document_id))
        s.flush()
        saved = [save_draft(s, document_id, d) for d in drafts]
        for inv in saved:
            inv.extraction_meta = {**inv.extraction_meta, "llm_usage": llm.usage.as_dict()}
        for inv in saved:
            revalidate(s, inv)
        db_pages = list(s.scalars(select(Page).where(Page.document_id == document_id)))
        n_chunks = index_document(s, document_id, db_pages, saved)
        doc = s.get(Document, document_id)
        doc.stage = None
        if not saved:
            doc.status, doc.error_code, doc.error_msg = "needs_review", None, "No invoice detected in document"
        else:
            doc.status = "needs_review" if any(i.review_status == "needs_review" for i in saved) else "completed"
            doc.error_code = doc.error_msg = None  # clear "attempt n failed, retrying" from an earlier attempt
    return {"extract_s": round(extract_s, 3), "invoices": len(drafts), "segments": segments_info[:200],
            "chunks": n_chunks, "llm": llm.usage.as_dict()}


STAGES = {"parse": parse_stage, "extract": extract_stage}
NEXT = {"parse": "extract", "extract": None}


def ensure_llm_configured() -> None:
    """Fail fast at upload/retry time instead of after OCR, with a clear message."""
    get_llm_client()


__all__ = ["NEXT", "STAGES", "DocError", "ErrorCode", "ensure_llm_configured"]
