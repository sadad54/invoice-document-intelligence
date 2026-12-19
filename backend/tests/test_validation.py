from datetime import date
from decimal import Decimal as D

from app.extract.extractor import build_field
from app.validate.rules import LineValues, review_status, validate_invoice


def fields(**vals) -> dict:
    base = {"invoice_number": "INV-1", "invoice_date": "2026-03-14", "supplier_name": "ACME", "currency": "GBP",
            "subtotal": "70.00", "tax": "14.00", "total": "84.00"}
    base.update(vals)
    return {k: build_field(k, v, 0.95, v, 1, True) for k, v in base.items()}


GOOD_LINES = [LineValues(1, D(100), D("0.25"), D("25.00")), LineValues(2, D(10), D("4.50"), D("45.00"))]
TODAY = date(2026, 12, 19)


def rules(issues):
    return sorted(i.rule for i in issues)


def test_clean_invoice_passes():
    issues = validate_invoice(fields(), GOOD_LINES, TODAY)
    assert issues == []
    assert review_status(issues) == "ok"


def test_required_missing():
    issues = validate_invoice(fields(invoice_number=None, total=None), [], TODAY)
    assert rules(issues).count("required_missing") == 2
    assert review_status(issues) == "needs_review"


def test_line_math():
    lines = [LineValues(1, D(100), D("0.25"), D("26.00")), GOOD_LINES[1]]
    issues = validate_invoice(fields(subtotal="71.00", total="85.00"), lines, TODAY)
    assert rules(issues) == ["line_math"]
    assert issues[0].details == {"line_no": 1, "expected": "25.00", "actual": "26.00"}


def test_tolerance_of_one_cent():
    lines = [LineValues(1, D(3), D("3.333"), D("10.00"))]  # 9.999 -> 10.00 rounds within tolerance
    assert validate_invoice(fields(subtotal="10.00", tax="0", total="10.00"), lines, TODAY) == []


def test_lines_vs_subtotal():
    assert rules(validate_invoice(fields(subtotal="75.00", total="89.00"), GOOD_LINES, TODAY)) == ["lines_vs_subtotal"]


def test_lines_vs_total_when_no_subtotal():
    issues = validate_invoice(fields(subtotal=None, total="90.00"), GOOD_LINES, TODAY)
    assert rules(issues) == ["lines_vs_total"]


def test_total_math():
    assert rules(validate_invoice(fields(total="99.00"), GOOD_LINES, TODAY)) == ["total_math"]


def test_unparseable_date_amount_currency():
    issues = validate_invoice(fields(invoice_date="31/31/2026", tax="abc", currency="XYZ"), [], TODAY)
    assert {"date_invalid", "amount_invalid", "currency_invalid"} <= set(rules(issues))


def test_future_and_due_before_issue():
    f = fields(invoice_date="2027-05-01", due_date="2027-04-01")
    assert {"date_in_future", "due_before_issue"} <= set(rules(validate_invoice(f, GOOD_LINES, TODAY)))


def test_low_confidence_and_ungrounded_trigger_review():
    f = fields()
    f["total"]["confidence"] = 0.3
    f["buyer_name"] = build_field("buyer_name", None, 0, None, None, False, "evidence_not_in_source")
    issues = validate_invoice(f, GOOD_LINES, TODAY)
    assert rules(issues) == ["low_confidence", "ungrounded_value"]
    assert review_status(issues) == "needs_review"


def test_missing_currency_is_info_only():
    issues = validate_invoice(fields(currency=None), GOOD_LINES, TODAY)
    assert [i.severity for i in issues] == ["info"]
    assert review_status(issues) == "ok"
