"""Hybrid search: keyword (Postgres full-text) + semantic (pgvector) ranked lists merged with
reciprocal rank fusion, on top of structured filters (supplier, dates, amount, status, currency)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.db.models import Chunk, Document, Invoice
from app.extract.normalize import norm_invoice_number
from app.search.embed import embed

RRF_K = 60
CANDIDATES = 100


@dataclass
class Filters:
    supplier: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    status: str | None = None
    min_total: Decimal | None = None
    max_total: Decimal | None = None
    currency: str | None = None


def _filtered(f: Filters) -> Select:
    q = select(Invoice.id)
    if f.supplier:
        q = q.where(or_(Invoice.supplier_name.ilike(f"%{f.supplier}%"), Invoice.supplier_norm.ilike(f"%{f.supplier.lower()}%")))
    if f.date_from:
        q = q.where(Invoice.invoice_date >= f.date_from)
    if f.date_to:
        q = q.where(Invoice.invoice_date <= f.date_to)
    if f.status:
        q = q.where(Invoice.review_status == f.status)
    if f.min_total is not None:
        q = q.where(Invoice.total >= f.min_total)
    if f.max_total is not None:
        q = q.where(Invoice.total <= f.max_total)
    if f.currency:
        q = q.where(Invoice.currency == f.currency.upper())
    return q


def search(session: Session, q: str | None, f: Filters, limit: int = 20, offset: int = 0) -> dict:
    allowed = _filtered(f).subquery()
    if not q or not q.strip():
        rows = session.execute(
            select(Invoice, Document.filename).join(Document, Document.id == Invoice.document_id)
            .where(Invoice.id.in_(select(allowed.c.id)))
            .order_by(Invoice.invoice_date.desc().nullslast(), Invoice.created_at.desc())
            .limit(limit).offset(offset)
        ).all()
        total = session.scalar(select(func.count()).select_from(allowed))
        return {"total": total, "results": [{"invoice": inv, "filename": fn, "score": None, "snippet": None,
                                             "keyword_rank": None, "vector_rank": None} for inv, fn in rows]}

    q = q.strip()
    tsq = func.websearch_to_tsquery("english", q)

    # Exact invoice-number hits go first in the keyword list.
    exact = list(session.scalars(select(Invoice.id).where(
        Invoice.invoice_number_norm == norm_invoice_number(q), Invoice.id.in_(select(allowed.c.id)))))

    kw_rows = session.execute(
        select(Chunk.invoice_id, func.max(func.ts_rank_cd(Chunk.tsv, tsq)).label("r"))
        .where(Chunk.tsv.op("@@")(tsq), Chunk.invoice_id.in_(select(allowed.c.id)))
        .group_by(Chunk.invoice_id).order_by(func.max(func.ts_rank_cd(Chunk.tsv, tsq)).desc()).limit(CANDIDATES)
    ).all()
    keyword = exact + [r.invoice_id for r in kw_rows if r.invoice_id not in exact]

    qvec = embed([q], is_query=True)[0]
    dist = Chunk.embedding.cosine_distance(qvec)
    vec_rows = session.execute(
        select(Chunk.invoice_id, Chunk.text, dist.label("d"))
        .where(Chunk.invoice_id.in_(select(allowed.c.id)))
        .order_by(dist).limit(CANDIDATES * 3)
    ).all()
    vector: list = []
    best_text: dict = {}
    for r in vec_rows:
        if r.invoice_id not in best_text:
            best_text[r.invoice_id] = r.text
            vector.append(r.invoice_id)

    scores: dict = {}
    kw_rank = {iid: i + 1 for i, iid in enumerate(keyword)}
    vec_rank = {iid: i + 1 for i, iid in enumerate(vector)}
    for iid, r in kw_rank.items():
        scores[iid] = scores.get(iid, 0) + 1 / (RRF_K + r)
    for iid, r in vec_rank.items():
        scores[iid] = scores.get(iid, 0) + 1 / (RRF_K + r)
    # Semantic-only matches with no keyword hit are kept, but only the strongest ones.
    ranked = sorted(scores, key=lambda i: -scores[i])
    ranked = [i for i in ranked if i in kw_rank or vec_rank[i] <= max(10, limit)]
    page = ranked[offset : offset + limit]

    invs = {inv.id: (inv, fn) for inv, fn in session.execute(
        select(Invoice, Document.filename).join(Document, Document.id == Invoice.document_id)
        .where(Invoice.id.in_(page))).all()}
    snippets = {}
    if page:
        for r in session.execute(
            select(Chunk.invoice_id, func.ts_headline("english", Chunk.text, tsq,
                                                       "MaxFragments=2,MaxWords=18,MinWords=6").label("h"))
            .where(Chunk.invoice_id.in_(page), Chunk.tsv.op("@@")(tsq))
        ).all():
            snippets.setdefault(r.invoice_id, r.h)
    results = []
    for iid in page:
        if iid not in invs:
            continue
        inv, fn = invs[iid]
        results.append({"invoice": inv, "filename": fn, "score": round(scores[iid], 5),
                        "snippet": snippets.get(iid) or (best_text.get(iid) or "")[:240],
                        "keyword_rank": kw_rank.get(iid), "vector_rank": vec_rank.get(iid)})
    return {"total": len(ranked), "results": results}
