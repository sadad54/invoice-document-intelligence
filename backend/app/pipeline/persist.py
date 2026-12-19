"""Write extraction results to the database and (re)validate stored invoices."""

from datetime import date
from decimal import Decimal

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db.models import Invoice, LineItem, ValidationError
from app.extract.extractor import InvoiceDraft
from app.extract.normalize import norm_invoice_number, norm_supplier
from app.pipeline.crosscheck import crosscheck_invoice
from app.validate.rules import Issue, LineValues, review_status, validate_invoice


def _dec(v) -> Decimal | None:
    return Decimal(v) if v not in (None, "") else None


def apply_typed_columns(inv: Invoice) -> None:
    """Copy normalised values from the JSONB fields into typed columns (filters, sorting, duplicates)."""
    f = inv.fields

    def n(name):
        return (f.get(name) or {}).get("normalized")

    inv.invoice_number = n("invoice_number")
    inv.invoice_number_norm = norm_invoice_number(n("invoice_number"))
    inv.supplier_name = n("supplier_name")
    inv.supplier_norm = norm_supplier(n("supplier_name"))
    inv.invoice_date = date.fromisoformat(n("invoice_date")) if n("invoice_date") else None
    inv.currency = n("currency")
    inv.subtotal, inv.tax, inv.total = _dec(n("subtotal")), _dec(n("tax")), _dec(n("total"))
    confs = [v["confidence"] for k, v in f.items() if v.get("value") and k in
             ("invoice_number", "invoice_date", "supplier_name", "total")]
    inv.min_confidence = min(confs) if confs else None


def _store_issues(session: Session, inv: Invoice, issues: list[Issue]) -> None:
    for i in issues:
        session.add(ValidationError(invoice_id=inv.id, rule=i.rule, severity=i.severity, field=i.field,
                                    message=i.message, details=i.details))


def save_draft(session: Session, document_id, draft: InvoiceDraft) -> Invoice:
    inv = Invoice(
        document_id=document_id, page_start=draft.page_start, page_end=draft.page_end,
        sheet_name=draft.sheet_name, fields=draft.fields, extraction_meta=draft.meta,
    )
    apply_typed_columns(inv)
    for n, li in enumerate(draft.line_items, start=1):
        inv.line_items.append(LineItem(line_no=n, description=li.description, quantity=li.quantity,
                                       unit_price=li.unit_price, amount=li.amount, evidence=li.evidence))
    session.add(inv)
    session.flush()
    return inv


def revalidate(session: Session, inv: Invoice, corrected: bool = False) -> list[Issue]:
    """Re-run every rule (business rules + duplicates + cross-source) and refresh the stored errors."""
    session.execute(delete(ValidationError).where(ValidationError.invoice_id == inv.id))
    lines = [LineValues(li.line_no, li.quantity, li.unit_price, li.amount) for li in inv.line_items]
    issues = validate_invoice(inv.fields, lines)
    issues += crosscheck_invoice(session, inv)
    _store_issues(session, inv, issues)
    if inv.review_status != "approved":
        inv.review_status = review_status(issues, corrected)
    session.flush()
    return issues
