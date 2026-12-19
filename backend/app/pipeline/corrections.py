"""Manual corrections: apply, log every change to the audit trail, re-validate."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.api.schemas import InvoicePatch
from app.db.models import Correction, Invoice, LineItem
from app.extract.extractor import build_field, normalize_value
from app.extract.schema import HEADER_FIELDS
from app.pipeline.persist import apply_typed_columns, revalidate


class CorrectionError(ValueError):
    pass


def _line_dict(li) -> dict:
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in
            {"description": li.description, "quantity": li.quantity, "unit_price": li.unit_price,
             "amount": li.amount}.items()}


def apply_patch(session: Session, inv: Invoice, patch: InvoicePatch) -> Invoice:
    unknown = set(patch.fields) - set(HEADER_FIELDS)
    if unknown:
        raise CorrectionError(f"Unknown field(s): {', '.join(sorted(unknown))}")
    fields = dict(inv.fields)
    changed = False
    for name, value in patch.fields.items():
        value = value.strip() if isinstance(value, str) and value.strip() else None
        old = fields.get(name) or {}
        if value is not None and normalize_value(name, value) is None:
            raise CorrectionError(f"'{value}' is not a valid value for {name}")
        if old.get("value") == value:
            # Re-submitting the same value is a reviewer confirming it: full confidence, audited.
            if value is not None and old.get("confidence", 1.0) < 1.0:
                fields[name] = {**old, "confidence": 1.0, "confirmed": True}
                session.add(Correction(invoice_id=inv.id, field=name, user=patch.user,
                                       old_value={"value": value, "confidence": old.get("confidence")},
                                       new_value={"value": value, "confidence": 1.0, "confirmed": True}))
                changed = True
            continue
        new = build_field(name, value, 1.0 if value else 0.0, "manual correction" if value else None, None, True)
        new["corrected"] = True
        fields[name] = new
        session.add(Correction(invoice_id=inv.id, field=name, user=patch.user,
                               old_value={"value": old.get("value"), "normalized": old.get("normalized")},
                               new_value={"value": value, "normalized": new["normalized"]}))
        changed = True
    inv.fields = fields  # reassign so SQLAlchemy sees the JSONB change

    if patch.line_items is not None:
        old_lines = [_line_dict(li) for li in inv.line_items]
        new_lines = [li.model_dump(mode="json") for li in patch.line_items]
        if old_lines != new_lines:
            inv.line_items.clear()
            session.flush()
            for n, li in enumerate(patch.line_items, start=1):
                inv.line_items.append(LineItem(line_no=n, description=li.description, quantity=li.quantity,
                                               unit_price=li.unit_price, amount=li.amount,
                                               evidence={"text": "manual correction", "page": None, "confidence": 1.0}))
            session.add(Correction(invoice_id=inv.id, field="line_items", user=patch.user,
                                   old_value={"lines": old_lines}, new_value={"lines": new_lines}))
            changed = True

    apply_typed_columns(inv)
    session.flush()
    if patch.approve:
        if inv.review_status != "approved":
            session.add(Correction(invoice_id=inv.id, field="review_status", user=patch.user,
                                   old_value={"value": inv.review_status}, new_value={"value": "approved"}))
        inv.review_status = "approved"
    elif changed and inv.review_status == "approved":
        inv.review_status = "needs_review"  # an edit after approval needs a fresh look
    revalidate(session, inv, corrected=changed or inv.review_status == "corrected")
    return inv
