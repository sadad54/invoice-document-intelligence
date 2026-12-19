from decimal import Decimal

from app.extract.extractor import PageText, extract_invoice, ground_extraction
from app.extract.grounding import ground_value
from app.extract.llm import MockLlmClient
from app.extract.normalize import (
    norm_invoice_number,
    norm_supplier,
    norm_text,
    parse_amount,
    parse_currency,
    parse_date,
)
from app.extract.schema import ExtractedField, InvoiceExtraction, invoice_json_schema
from app.extract.sheet import extract_sheet, map_columns_rules
from app.parsers import parse_file, sniff
from app.segment.segmenter import segment_pages
from tests import factories as f


class FakeLlm:
    """Returns a canned response, to test what the pipeline does with model output."""

    provider = "fake"

    def __init__(self, response: dict):
        self.response = response
        self.usage = MockLlmClient().usage

    def complete_json(self, system, user, schema, name, role="extract"):
        return self.response


# --- normalisation ---------------------------------------------------------------------------------

def test_parse_amount_formats():
    assert parse_amount("$1,234.50") == Decimal("1234.50")
    assert parse_amount("1.234,50 €") == Decimal("1234.50")
    assert parse_amount("12,50") == Decimal("12.50")
    assert parse_amount("(84.00)") == Decimal("-84.00")
    assert parse_amount("n/a") is None


def test_parse_date_and_currency():
    assert parse_date("14/03/2026").isoformat() == "2026-03-14"
    assert parse_date("2026-03-14").isoformat() == "2026-03-14"
    assert parse_date("March 14, 2026").isoformat() == "2026-03-14"
    assert parse_currency("£") == "GBP" and parse_currency("Currency: usd") == "USD"


def test_normalised_keys():
    assert norm_supplier("ACME Supplies Ltd.") == norm_supplier("Acme Supplies Limited") == "acme supplies"
    assert norm_invoice_number("INV-1001") == norm_invoice_number("inv 1001") == "INV1001"


# --- grounding ------------------------------------------------------------------------------------

def test_strict_schema_is_closed_and_fully_required():
    schema = invoice_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    for prop in schema["properties"]["invoice_number"]["properties"]:
        assert prop in schema["properties"]["invoice_number"]["required"]


def test_ground_value_accepts_ocr_spacing_differences():
    pages = {1: norm_text("Invoice Date:2026-03-14")}
    g = ground_value("2026-03-14", "Invoice Date: 2026-03-14", 1, pages, "date")
    assert g.grounded and g.value == "2026-03-14"


def test_invented_value_is_nulled():
    """The model claims a total that isn't in the document: it must be dropped, not stored."""
    pages = [PageText(1, f.INVOICE_A)]
    parsed = InvoiceExtraction(
        invoice_number=ExtractedField(value="INV-1001", confidence=0.95, evidence="Invoice No: INV-1001", page=1),
        total=ExtractedField(value="99.99", confidence=0.95, evidence="Total: 99.99", page=1),
        buyer_name=ExtractedField(value="Initech", confidence=0.9, evidence="Bill To: Northwind Traders", page=1),
    )
    draft = ground_extraction(parsed, pages, {})
    assert draft.fields["invoice_number"]["value"] == "INV-1001"
    assert draft.fields["total"]["value"] is None
    assert draft.fields["total"]["reason"] == "evidence_not_in_source"
    assert draft.fields["buyer_name"]["value"] is None  # evidence real, value not in it
    assert draft.fields["buyer_name"]["reason"] == "value_not_in_evidence"
    assert {"total", "buyer_name"} <= set(draft.meta["ungrounded"])


def test_wrong_page_number_is_corrected():
    pages = [PageText(1, "cover letter"), PageText(2, f.INVOICE_A)]
    parsed = InvoiceExtraction(
        total=ExtractedField(value="84.00", confidence=0.9, evidence="Total: 84.00", page=1))
    draft = ground_extraction(parsed, pages, {})
    assert draft.fields["total"]["evidence"]["page"] == 2


def test_ocr_confidence_scales_field_confidence():
    pages = [PageText(1, f.INVOICE_A, ocr_confidence=0.45)]
    parsed = InvoiceExtraction(
        total=ExtractedField(value="84.00", confidence=1.0, evidence="Total: 84.00", page=1))
    assert ground_extraction(parsed, pages, {}).fields["total"]["confidence"] == 0.5


def test_mock_extractor_end_to_end():
    draft = extract_invoice([PageText(1, f.INVOICE_A)], MockLlmClient())
    assert draft.value("invoice_number") == "INV-1001"
    assert draft.value("invoice_date") == "2026-03-14"
    assert draft.value("total") == "84.00"
    assert draft.value("tax") == "14.00"
    assert draft.value("currency") == "GBP"
    assert len(draft.line_items) == 2
    assert draft.line_items[0].amount == Decimal("25.00")


# --- segmentation ---------------------------------------------------------------------------------

def test_segmentation_splits_by_page_markers_and_numbers():
    pages = [
        (1, "ACME\nInvoice No: A-1\nPage 1 of 2\nitems..."),
        (2, "more items\nPage 2 of 2\nTotal: 10.00"),
        (3, "Globex\nInvoice No: B-2\nTotal 5.00"),
        (4, "Globex\nInvoice No: B-2\nTotal 5.00 (copy)"),
        (5, "Initech\nINVOICE\nInvoice No: C-3"),
    ]
    segs = segment_pages(pages, llm=None)
    assert [s.pages for s in segs] == [[1, 2], [3, 4], [5]]


def test_segmentation_uses_classifier_only_when_ambiguous():
    calls = []

    class Spy(FakeLlm):
        def complete_json(self, system, user, schema, name, role="extract"):
            calls.append(name)
            return {"starts_new_invoice": False, "confidence": 0.9, "reason": "continuation"}

    pages = [(1, "ACME\nInvoice No: A-1"), (2, "line items without any marker"), (3, "Invoice No: B-2")]
    segs = segment_pages(pages, Spy({}))
    assert [s.pages for s in segs] == [[1, 2], [3]]
    assert calls == ["page_boundary"]


# --- spreadsheets ---------------------------------------------------------------------------------

def test_column_mapping_rules():
    m = map_columns_rules(["Invoice No", "Invoice Date", "Vendor", "Item", "Qty", "Rate", "Line Total", "VAT"])
    assert m["invoice_number"] == 0 and m["supplier_name"] == 2 and m["unit_price"] == 5
    assert m["amount"] == 6 and m["tax"] == 7


def test_sheet_groups_rows_into_invoices():
    page = parse_file(f.xlsx(), sniff(f.xlsx(), "a.xlsx"))[0]
    drafts = extract_sheet(1, page.sheet_name, page.meta, llm=None)
    assert [d.value("invoice_number") for d in drafts] == ["INV-1001", "GX-2002"]
    inv = drafts[0]
    assert inv.value("total") == "84.00" and len(inv.line_items) == 2
    assert inv.fields["total"]["evidence"]["text"].startswith("Invoices!row 4")


def test_sheet_without_header_returns_none():
    assert extract_sheet(1, "S", {"header": [], "rows": [["a"]], "row_numbers": [1]}, None) is None


def test_line_description_strips_copied_number_columns():
    from app.extract.extractor import clean_description

    vals = {"quantity": "50", "unit_price": "87.00", "amount": "4,350.00"}
    assert clean_description("Freight charge  50  87.00  4,350.00", vals) == "Freight charge"
    # numbers that are part of the product name are kept
    assert clean_description("LED panel 600x600", {"amount": "371.52"}) == "LED panel 600x600"
    assert clean_description("Steel bolts M8 100", {"quantity": "2", "amount": "5.00"}) == "Steel bolts M8 100"
