"""Build search chunks: page text windows plus one summary chunk per invoice, each embedded."""

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db.models import Chunk, Invoice, Page
from app.search.embed import embed

CHUNK_CHARS = 900
OVERLAP = 120


def _windows(text: str) -> list[str]:
    text = text.strip()
    if len(text) <= CHUNK_CHARS:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + CHUNK_CHARS)
        if end < len(text):
            nl = text.rfind("\n", start + CHUNK_CHARS // 2, end)
            end = nl if nl > 0 else end
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - OVERLAP, start + 1)
    return [c for c in out if c]


def invoice_summary(inv: Invoice) -> str:
    items = "; ".join(li.description for li in inv.line_items[:20] if li.description)
    return (f"Invoice {inv.invoice_number or '?'} from {inv.supplier_name or 'unknown supplier'} "
            f"dated {inv.invoice_date or '?'}, total {inv.currency or ''} {inv.total or '?'}. Items: {items}")


def index_document(session: Session, document_id, pages: list[Page], invoices: list[Invoice]) -> int:
    session.execute(delete(Chunk).where(Chunk.document_id == document_id))

    def owner(page_no: int):
        for inv in invoices:
            if inv.page_start <= page_no <= inv.page_end and inv.sheet_name is None:
                return inv.id
        return None

    records: list[tuple[int, object, str]] = []
    for p in pages:
        for w in _windows(p.text):
            records.append((p.page_no, owner(p.page_no), w))
    for inv in invoices:
        records.append((inv.page_start, inv.id, invoice_summary(inv)))

    batch = 128
    for i in range(0, len(records), batch):
        part = records[i : i + batch]
        vecs = embed([r[2] for r in part])
        session.add_all(Chunk(document_id=document_id, page_no=pn, invoice_id=iid, text=t, embedding=v)
                        for (pn, iid, t), v in zip(part, vecs, strict=True))
    session.flush()
    return len(records)
