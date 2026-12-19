"""Business-rule validation with exact Decimal arithmetic and a ±0.01 tolerance.

Operates on plain data (normalised field values + line items) so it runs the same way on a fresh
extraction and on a record after a manual correction.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.core.config import get_settings
from app.extract.schema import REQUIRED_FIELDS

TWO = Decimal("0.01")


@dataclass
class Issue:
    rule: str
    severity: str  # error | warning | info (info does not trigger review)
    field: str | None
    message: str
    details: dict = field(default_factory=dict)


@dataclass
class LineValues:
    line_no: int
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None


def _dec(v) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v))
    except Exception:  # noqa: BLE001
        return None


def _s(d: Decimal) -> str:
    return str(d.quantize(TWO))


def validate_invoice(fields: dict[str, dict], lines: list[LineValues], today: date | None = None) -> list[Issue]:
    """fields: name -> {"value": raw, "normalized": str|None, "confidence": float, "grounded": bool, ...}"""
    s = get_settings()
    tol = Decimal(s.amount_tolerance)
    today = today or date.today()
    issues: list[Issue] = []

    def norm(name):
        return (fields.get(name) or {}).get("normalized")

    def raw(name):
        return (fields.get(name) or {}).get("value")

    # 1. Required fields
    for name in REQUIRED_FIELDS:
        if not norm(name):
            issues.append(Issue("required_missing", "error", name, f"Required field '{name}' is missing"))

    # 2. Parseable values: printed but couldn't be read as a date / amount / currency
    for name in ("invoice_date", "due_date"):
        if raw(name) and not norm(name):
            issues.append(Issue("date_invalid", "error", name, f"'{raw(name)}' is not a valid date"))
    for name in ("subtotal", "tax", "total"):
        if raw(name) and not norm(name):
            issues.append(Issue("amount_invalid", "error", name, f"'{raw(name)}' is not a valid amount"))
    if raw("currency") and not norm("currency"):
        issues.append(Issue("currency_invalid", "error", "currency", f"Unknown currency '{raw('currency')}'"))
    elif not norm("currency"):
        issues.append(Issue("currency_missing", "info", "currency", "Currency not stated on the invoice"))

    inv_date = date.fromisoformat(norm("invoice_date")) if norm("invoice_date") else None
    due = date.fromisoformat(norm("due_date")) if norm("due_date") else None
    if inv_date and inv_date > today:
        issues.append(Issue("date_in_future", "warning", "invoice_date", f"Invoice date {inv_date} is in the future"))
    if inv_date and due and due < inv_date:
        issues.append(Issue("due_before_issue", "warning", "due_date", "Due date is before the invoice date"))

    # 3. Line arithmetic: qty x unit price = line amount
    for li in lines:
        if li.quantity is not None and li.unit_price is not None and li.amount is not None:
            expected = (li.quantity * li.unit_price).quantize(TWO)
            if abs(expected - li.amount) > tol:
                issues.append(Issue(
                    "line_math", "error", f"line_items[{li.line_no}]",
                    f"Line {li.line_no}: {li.quantity} x {li.unit_price} = {_s(expected)}, but amount is {_s(li.amount)}",
                    {"line_no": li.line_no, "expected": _s(expected), "actual": _s(li.amount)},
                ))

    subtotal, tax, total = _dec(norm("subtotal")), _dec(norm("tax")), _dec(norm("total"))
    amounts = [li.amount for li in lines]

    # 4. Line items add up to the subtotal (or to total - tax when no subtotal is printed)
    if lines and all(a is not None for a in amounts):
        line_sum = sum(amounts, Decimal(0))
        if subtotal is not None:
            if abs(line_sum - subtotal) > tol:
                issues.append(Issue("lines_vs_subtotal", "error", "subtotal",
                                    f"Line items sum to {_s(line_sum)}, subtotal is {_s(subtotal)}",
                                    {"expected": _s(line_sum), "actual": _s(subtotal)}))
        elif total is not None:
            expected = line_sum + (tax or Decimal(0))
            if abs(expected - total) > tol:
                issues.append(Issue("lines_vs_total", "error", "total",
                                    f"Line items ({_s(line_sum)}) + tax ({_s(tax or Decimal(0))}) = {_s(expected)}, "
                                    f"total is {_s(total)}", {"expected": _s(expected), "actual": _s(total)}))

    # 5. Subtotal + tax = total
    if subtotal is not None and total is not None:
        expected = subtotal + (tax or Decimal(0))
        if abs(expected - total) > tol:
            issues.append(Issue("total_math", "error", "total",
                                f"Subtotal ({_s(subtotal)}) + tax ({_s(tax or Decimal(0))}) = {_s(expected)}, "
                                f"total is {_s(total)}", {"expected": _s(expected), "actual": _s(total)}))
    if total is not None and total < 0:
        issues.append(Issue("negative_total", "warning", "total", "Total is negative (credit note?)"))

    # 6. Extraction quality: low confidence and values removed by grounding
    for name, f in fields.items():
        if f.get("value") and f.get("confidence", 1) < s.confidence_threshold:
            issues.append(Issue("low_confidence", "warning", name,
                                f"Low confidence ({f['confidence']:.2f}) for '{name}'",
                                {"confidence": f["confidence"]}))
        if f.get("grounded") is False:
            issues.append(Issue("ungrounded_value", "warning", name,
                                f"Model returned a value for '{name}' that is not in the document; it was discarded",
                                {"reason": f.get("reason")}))
    return issues


def review_status(issues: list[Issue], corrected: bool = False) -> str:
    """Any rule failure or low-confidence field sends the record to review."""
    if any(i.severity in ("error", "warning") for i in issues):
        return "needs_review"
    return "corrected" if corrected else "ok"
