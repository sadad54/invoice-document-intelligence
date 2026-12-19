"""Extraction contract. Every value is the text as printed, or null; every value carries evidence."""

from pydantic import BaseModel, Field

HEADER_FIELDS = [
    "invoice_number",
    "invoice_date",
    "due_date",
    "supplier_name",
    "buyer_name",
    "currency",
    "subtotal",
    "tax",
    "total",
]
REQUIRED_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "total"]
AMOUNT_FIELDS = {"subtotal", "tax", "total"}
DATE_FIELDS = {"invoice_date", "due_date"}
LINE_FIELDS = ["description", "quantity", "unit_price", "amount"]


class ExtractedField(BaseModel):
    value: str | None = None
    confidence: float = Field(default=0.0, ge=0, le=1)
    evidence: str | None = None
    page: int | None = None


class ExtractedLineItem(BaseModel):
    description: str | None = None
    quantity: str | None = None
    unit_price: str | None = None
    amount: str | None = None
    evidence: str | None = None
    page: int | None = None
    confidence: float = Field(default=0.0, ge=0, le=1)


class InvoiceExtraction(BaseModel):
    invoice_number: ExtractedField = ExtractedField()
    invoice_date: ExtractedField = ExtractedField()
    due_date: ExtractedField = ExtractedField()
    supplier_name: ExtractedField = ExtractedField()
    buyer_name: ExtractedField = ExtractedField()
    currency: ExtractedField = ExtractedField()
    subtotal: ExtractedField = ExtractedField()
    tax: ExtractedField = ExtractedField()
    total: ExtractedField = ExtractedField()
    line_items: list[ExtractedLineItem] = []


def _nullable(t: str) -> dict:
    return {"type": [t, "null"]}


def _field_schema(desc: str) -> dict:
    return {
        "type": "object",
        "description": desc,
        "properties": {
            "value": {**_nullable("string"), "description": "Value exactly as printed, or null if absent"},
            "confidence": {"type": "number", "description": "0..1, how sure you are"},
            "evidence": {**_nullable("string"),
                         "description": "Verbatim snippet copied from the document that contains the value"},
            "page": {**_nullable("integer"), "description": "Page number the evidence is on"},
        },
        "required": ["value", "confidence", "evidence", "page"],
        "additionalProperties": False,
    }


FIELD_DESCRIPTIONS = {
    "invoice_number": "Invoice number / ID",
    "invoice_date": "Invoice issue date",
    "due_date": "Payment due date",
    "supplier_name": "Seller / supplier company name (who issued the invoice)",
    "buyer_name": "Customer / bill-to name",
    "currency": "Currency code or symbol as printed",
    "subtotal": "Subtotal before tax",
    "tax": "Total tax / VAT / GST amount",
    "total": "Grand total / amount due",
}


def invoice_json_schema() -> dict:
    """Strict JSON schema (all properties required, nullable via union types, closed objects)."""
    line_item = {
        "type": "object",
        "properties": {
            "description": _nullable("string"),
            "quantity": _nullable("string"),
            "unit_price": _nullable("string"),
            "amount": _nullable("string"),
            "evidence": {**_nullable("string"), "description": "The full line copied verbatim"},
            "page": _nullable("integer"),
            "confidence": {"type": "number"},
        },
        "required": ["description", "quantity", "unit_price", "amount", "evidence", "page", "confidence"],
        "additionalProperties": False,
    }
    props = {name: _field_schema(FIELD_DESCRIPTIONS[name]) for name in HEADER_FIELDS}
    props["line_items"] = {"type": "array", "items": line_item}
    return {
        "type": "object",
        "properties": props,
        "required": [*HEADER_FIELDS, "line_items"],
        "additionalProperties": False,
    }


BOUNDARY_SCHEMA = {
    "type": "object",
    "properties": {
        "starts_new_invoice": {"type": "boolean"},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
    },
    "required": ["starts_new_invoice", "confidence", "reason"],
    "additionalProperties": False,
}

CANONICAL_COLUMNS = [
    "invoice_number", "invoice_date", "due_date", "supplier_name", "buyer_name", "currency",
    "description", "quantity", "unit_price", "amount", "subtotal", "tax", "total",
]


def column_mapping_schema() -> dict:
    return {
        "type": "object",
        "properties": {c: _nullable("string") for c in CANONICAL_COLUMNS},
        "required": CANONICAL_COLUMNS,
        "additionalProperties": False,
    }
