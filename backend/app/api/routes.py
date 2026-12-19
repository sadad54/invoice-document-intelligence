import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, selectinload

from app.api import schemas as S
from app.api.deps import require_api_key
from app.core.config import get_settings
from app.core.errors import DocError, ErrorCode
from app.db.models import Document, Invoice, Job, Page, ValidationError
from app.db.session import get_db
from app.parsers.detect import check_extension, safe_filename, sniff
from app.pipeline.corrections import CorrectionError, apply_patch
from app.search.hybrid import Filters, search
from app.storage import files
from app.workers import queue
from app.workers.runner import create_job

router = APIRouter(dependencies=[Depends(require_api_key)])

STAGE_WEIGHT = {"parse": 0.6, "extract": 0.4}


def _get_doc(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return doc


async def _read_limited(upload: UploadFile, limit: int) -> bytes:
    chunks, size = [], 0
    while chunk := await upload.read(1024 * 1024):
        size += len(chunk)
        if size > limit:
            raise DocError(ErrorCode.TOO_LARGE, f"File exceeds the {limit // (1024 * 1024)} MB limit")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/documents", response_model=list[S.UploadResult], status_code=status.HTTP_202_ACCEPTED,
             tags=["documents"], summary="Upload one or more files for processing")
async def upload_documents(files_in: list[UploadFile] = File(..., alias="files"), db: Session = Depends(get_db)):
    s = get_settings()
    if len(files_in) > s.max_files_per_request:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"At most {s.max_files_per_request} files per request")
    results: list[S.UploadResult] = []
    to_enqueue = []
    for up in files_in:
        name = safe_filename(up.filename or "upload")
        try:
            check_extension(name)
            data = await _read_limited(up, s.max_upload_mb * 1024 * 1024)
            ftype = sniff(data, name)
        except DocError as e:
            results.append(S.UploadResult(filename=name, accepted=False, error_code=e.code.value, error=e.message))
            continue
        sha = files.sha256_bytes(data)
        existing = db.scalar(select(Document).where(Document.sha256 == sha))
        if existing:
            results.append(S.UploadResult(filename=name, accepted=True, document_id=existing.id, duplicate=True,
                                          status=existing.status))
            continue
        files.save(data)
        doc = Document(filename=name, mime_type=ftype.mime, file_kind=ftype.kind, sha256=sha, size_bytes=len(data))
        db.add(doc)
        db.flush()
        job = create_job(db, doc.id, "parse")
        db.commit()
        to_enqueue.append(job.id)
        results.append(S.UploadResult(filename=name, accepted=True, document_id=doc.id, status=doc.status))
    for job_id in to_enqueue:
        queue.enqueue(job_id, "parse")
    return results


@router.get("/documents", response_model=list[S.DocumentListItem], tags=["documents"])
def list_documents(status_: str | None = Query(None, alias="status"), limit: int = Query(100, le=500),
                   offset: int = 0, db: Session = Depends(get_db)):
    counts = (select(Invoice.document_id, func.count().label("n"),
                     func.sum(case((Invoice.review_status == "needs_review", 1), else_=0)).label("r"))
              .group_by(Invoice.document_id).subquery())
    q = (select(Document, func.coalesce(counts.c.n, 0), func.coalesce(counts.c.r, 0))
         .outerjoin(counts, counts.c.document_id == Document.id)
         .order_by(Document.created_at.desc()).limit(limit).offset(offset))
    if status_:
        q = q.where(Document.status == status_)
    out = []
    for doc, n, r in db.execute(q).all():
        item = S.DocumentListItem.model_validate(doc)
        item.invoice_count, item.needs_review_count = n, r
        out.append(item)
    return out


@router.get("/documents/{doc_id}/status", response_model=S.StatusOut, tags=["documents"])
def document_status(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    jobs = list(db.scalars(select(Job).where(Job.document_id == doc_id).order_by(Job.created_at)))
    progress = 0.0
    done_stages = {j.stage for j in jobs if j.status == "succeeded"}
    for stage, w in STAGE_WEIGHT.items():
        if stage in done_stages:
            progress += w
        elif stage == "parse" and doc.page_count:
            progress += w * min(1.0, doc.pages_done / doc.page_count)
    if doc.status in ("completed", "needs_review"):
        progress = 1.0
    return S.StatusOut(document=S.DocumentOut.model_validate(doc), progress=round(progress, 3),
                       jobs=[S.JobOut.model_validate(j) for j in jobs])


def _invoice_query():
    return select(Invoice).options(selectinload(Invoice.line_items), selectinload(Invoice.validation_errors),
                                   selectinload(Invoice.corrections))


@router.get("/documents/{doc_id}/results", response_model=S.ResultsOut, tags=["documents"])
def document_results(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    invoices = db.scalars(_invoice_query().where(Invoice.document_id == doc_id)
                          .order_by(Invoice.page_start, Invoice.created_at)).all()
    return S.ResultsOut(document=S.DocumentOut.model_validate(doc),
                        invoices=[S.InvoiceOut.model_validate(i) for i in invoices])


@router.get("/documents/{doc_id}/pages", response_model=list[S.PageOut], tags=["documents"])
def document_pages(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    _get_doc(db, doc_id)
    return db.scalars(select(Page).where(Page.document_id == doc_id).order_by(Page.page_no)).all()


@router.get("/documents/{doc_id}/file", tags=["documents"], summary="Original file (for the viewer)")
def document_file(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    return Response(files.load(doc.sha256), media_type=doc.mime_type,
                    headers={"Content-Disposition": f'inline; filename="{doc.filename}"',
                             "X-Content-Type-Options": "nosniff"})


@router.get("/documents/{doc_id}/pages/{page_no}/image", tags=["documents"],
            summary="One PDF page rendered to PNG, with the evidence snippet boxed")
def document_page_image(doc_id: uuid.UUID, page_no: int, highlight: str | None = Query(None, max_length=500),
                        width: int = Query(900, ge=200, le=2000), db: Session = Depends(get_db)):
    doc = _get_doc(db, doc_id)
    if doc.file_kind != "pdf":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only PDFs are rendered page by page")
    import pymupdf

    with pymupdf.open(stream=files.load(doc.sha256), filetype="pdf") as pdf:
        if not 1 <= page_no <= pdf.page_count:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Page out of range")
        page = pdf[page_no - 1]
        if highlight:
            # Box the evidence where it sits on the page (text-layer pages; OCR pages show it in the text view).
            needle = " ".join(highlight.split())
            rects = page.search_for(needle) or [r for part in needle.split("  ") for r in page.search_for(part)]
            for r in rects[:20]:
                annot = page.add_rect_annot(r + (-2, -2, 2, 2))
                annot.set_colors(stroke=(0.95, 0.6, 0), fill=(1, 0.9, 0.2))
                annot.set_opacity(0.45)
                annot.update()
        zoom = width / page.rect.width
        png = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), annots=True).tobytes("png")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/invoices/{inv_id}", response_model=S.InvoiceOut, tags=["invoices"])
def get_invoice(inv_id: uuid.UUID, db: Session = Depends(get_db)):
    inv = db.scalar(_invoice_query().where(Invoice.id == inv_id))
    if not inv:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invoice not found")
    return inv


@router.patch("/invoices/{inv_id}", response_model=S.InvoiceOut, tags=["invoices"],
              summary="Correct fields / line items, re-validate, log to the audit trail")
def patch_invoice(inv_id: uuid.UUID, patch: S.InvoicePatch, db: Session = Depends(get_db)):
    inv = db.scalar(_invoice_query().where(Invoice.id == inv_id).with_for_update(of=Invoice))
    if not inv:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invoice not found")
    try:
        apply_patch(db, inv, patch)
    except CorrectionError as e:
        db.rollback()
        raise HTTPException(422, str(e)) from e
    doc = db.get(Document, inv.document_id)
    statuses = db.scalars(select(Invoice.review_status).where(Invoice.document_id == doc.id)).all()
    doc.status = "needs_review" if "needs_review" in statuses else "completed"
    db.commit()
    db.expire_all()
    return db.scalar(_invoice_query().where(Invoice.id == inv_id))


@router.post("/jobs/{job_id}/retry", response_model=S.JobOut, tags=["jobs"], summary="Reprocess a failed job")
def retry_job(job_id: uuid.UUID, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    if job.status not in ("failed", "dead"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Job is '{job.status}'; only failed or dead jobs can be retried")
    job.status, job.attempts, job.error_code, job.error_msg = "queued", 0, None, None
    doc = db.get(Document, job.document_id)
    doc.status, doc.error_code, doc.error_msg = "queued", None, None
    db.commit()
    queue.enqueue(job.id, job.stage)
    db.refresh(job)
    return job


@router.get("/review-queue", response_model=list[S.ReviewItem], tags=["invoices"])
def review_queue(limit: int = Query(100, le=500), offset: int = 0, db: Session = Depends(get_db)):
    rows = db.execute(
        select(Invoice, Document.filename).join(Document, Document.id == Invoice.document_id)
        .options(selectinload(Invoice.validation_errors))
        .where(Invoice.review_status == "needs_review")
        .order_by(Invoice.min_confidence.asc().nullsfirst(), Invoice.created_at).limit(limit).offset(offset)
    ).all()
    return [S.ReviewItem(invoice=S.InvoiceSummary.model_validate(inv), filename=fn,
                         errors=[S.ValidationErrorOut.model_validate(e) for e in inv.validation_errors
                                 if e.severity != "info"]) for inv, fn in rows]


@router.get("/search", response_model=S.SearchOut, tags=["search"],
            summary="Keyword + semantic search with field filters (reciprocal rank fusion)")
def search_invoices(q: str | None = None, supplier: str | None = None, from_: date | None = Query(None, alias="from"),
                    to: date | None = None, status_: str | None = Query(None, alias="status"),
                    min_total: Decimal | None = None, max_total: Decimal | None = None,
                    currency: str | None = None, limit: int = Query(20, le=100), offset: int = 0,
                    db: Session = Depends(get_db)):
    out = search(db, q, Filters(supplier, from_, to, status_, min_total, max_total, currency), limit, offset)
    return S.SearchOut(total=out["total"], results=[
        S.SearchHit(invoice=S.InvoiceSummary.model_validate(r["invoice"]), filename=r["filename"],
                    score=r["score"], snippet=r["snippet"], keyword_rank=r["keyword_rank"],
                    vector_rank=r["vector_rank"]) for r in out["results"]])


@router.get("/stats", tags=["documents"], summary="Counts for the dashboard header")
def stats(db: Session = Depends(get_db)):
    docs = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    invs = dict(db.execute(select(Invoice.review_status, func.count()).group_by(Invoice.review_status)).all())
    rules = dict(db.execute(select(ValidationError.rule, func.count()).where(ValidationError.severity != "info")
                            .group_by(ValidationError.rule)).all())
    return {"documents": docs, "invoices": invs, "validation_rules": rules}
