"""Duplicate detection and cross-verification between sources.

- Same invoice (normalised supplier + invoice number) twice in the same kind of source (two PDFs, or
  twice inside one file) -> `duplicate_invoice` error on the later one; if the copies disagree on any
  amount/date/currency, also `cross_source_mismatch` on both (PDF-PDF cross-verification).
- Same invoice in a PDF/image and in a spreadsheet -> cross-verification: every shared field is compared
  and disagreements become `cross_source_mismatch` errors on both records; agreement is recorded as info.
"""

from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import Document, Invoice, ValidationError
from app.validate.rules import Issue

COMPARED = ["supplier_norm", "invoice_date", "currency", "subtotal", "tax", "total"]
TOL = Decimal("0.01")


def _family(kind: str) -> str:
    return "spreadsheet" if kind == "spreadsheet" else "document"


def _differs(a, b) -> bool:
    if a is None or b is None:
        return False  # missing on one side is not a disagreement (required-field rules cover it)
    if isinstance(a, Decimal):
        return abs(a - b) > TOL
    return a != b


def _same_supplier(a: Invoice, b: Invoice) -> bool:
    return a.supplier_norm is None or b.supplier_norm is None or a.supplier_norm == b.supplier_norm


def crosscheck_invoice(session: Session, inv: Invoice) -> list[Issue]:
    if not inv.invoice_number_norm:
        return []
    my_kind = session.get(Document, inv.document_id).file_kind
    rows = session.execute(
        select(Invoice, Document.file_kind, Document.filename)
        .join(Document, Document.id == Invoice.document_id)
        .where(Invoice.invoice_number_norm == inv.invoice_number_norm, Invoice.id != inv.id)
    ).all()
    issues: list[Issue] = []
    for other, other_kind, other_name in rows:
        if not _same_supplier(inv, other):
            continue
        ref = {"other_invoice_id": str(other.id), "other_document_id": str(other.document_id),
               "other_filename": other_name}
        mismatches = []
        for col in COMPARED:
            a, b = getattr(inv, col), getattr(other, col)
            if _differs(a, b):
                mismatches.append({"field": col, "this": str(a), "other": str(b)})
        if _family(my_kind) == _family(other_kind):
            where = "in the same file" if other.document_id == inv.document_id else f"in {other_name}"
            # Only the later record is flagged as the duplicate, so the original stays clean.
            if (other.created_at, str(other.id)) < (inv.created_at or other.created_at, str(inv.id)):
                issues.append(Issue("duplicate_invoice", "error", "invoice_number",
                                    f"Duplicate of invoice {other.invoice_number} {where}", ref))
            if not mismatches:
                continue  # PDF-PDF copies that disagree fall through to the mismatch check below
        if mismatches:
            for m in mismatches:
                issues.append(Issue("cross_source_mismatch", "error", m["field"].replace("_norm", "_name"),
                                    f"{m['field']}: '{m['this']}' here vs '{m['other']}' in {other_name}",
                                    {**ref, **m}))
            _flag_other(session, other, inv, mismatches)
        else:
            issues.append(Issue("cross_verified", "info", None, f"Matches the record in {other_name}", ref))
    return issues


def _flag_other(session: Session, other: Invoice, inv: Invoice, mismatches: list[dict]) -> None:
    """Mirror the mismatch onto the other record so it shows up in its review too."""
    doc_name = session.get(Document, inv.document_id).filename
    session.execute(delete(ValidationError).where(
        ValidationError.invoice_id == other.id, ValidationError.rule.in_(["cross_source_mismatch", "cross_verified"]),
        ValidationError.details["other_invoice_id"].astext == str(inv.id),
    ))
    for m in mismatches:
        session.add(ValidationError(
            invoice_id=other.id, rule="cross_source_mismatch", severity="error",
            field=m["field"].replace("_norm", "_name"),
            message=f"{m['field']}: '{m['other']}' here vs '{m['this']}' in {doc_name}",
            details={"other_invoice_id": str(inv.id), "other_document_id": str(inv.document_id),
                     "other_filename": doc_name, "field": m["field"], "this": m["other"], "other": m["this"]},
        ))
    if other.review_status != "approved":
        other.review_status = "needs_review"
        other_doc = session.get(Document, other.document_id)
        if other_doc.status == "completed":
            other_doc.status = "needs_review"  # the earlier file now has something to review too
