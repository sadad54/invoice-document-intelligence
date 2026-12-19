import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UploadResult(BaseModel):
    filename: str
    accepted: bool
    document_id: uuid.UUID | None = None
    duplicate: bool = False
    status: str | None = None
    error_code: str | None = None
    error: str | None = None


class JobOut(ORM):
    id: uuid.UUID
    stage: str
    status: str
    attempts: int
    max_attempts: int
    error_code: str | None
    error_msg: str | None
    timings: dict
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class DocumentOut(ORM):
    id: uuid.UUID
    filename: str
    mime_type: str
    file_kind: str
    size_bytes: int
    page_count: int | None
    pages_done: int
    status: str
    stage: str | None
    error_code: str | None
    error_msg: str | None
    created_at: datetime
    updated_at: datetime


class DocumentListItem(DocumentOut):
    invoice_count: int = 0
    needs_review_count: int = 0


class StatusOut(BaseModel):
    document: DocumentOut
    progress: float = Field(description="0..1 overall progress across both stages")
    jobs: list[JobOut]


class LineItemOut(ORM):
    id: int
    line_no: int
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    evidence: dict


class ValidationErrorOut(ORM):
    id: int
    rule: str
    severity: str
    field: str | None
    message: str
    details: dict


class CorrectionOut(ORM):
    id: int
    field: str
    old_value: Any
    new_value: Any
    user: str
    created_at: datetime


class InvoiceSummary(ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    page_start: int
    page_end: int
    sheet_name: str | None
    invoice_number: str | None
    supplier_name: str | None
    invoice_date: date | None
    currency: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    review_status: str
    min_confidence: float | None


class InvoiceOut(InvoiceSummary):
    fields: dict
    extraction_meta: dict
    line_items: list[LineItemOut]
    validation_errors: list[ValidationErrorOut]
    corrections: list[CorrectionOut]


class ResultsOut(BaseModel):
    document: DocumentOut
    invoices: list[InvoiceOut]


class PageOut(ORM):
    page_no: int
    sheet_name: str | None
    method: str
    ocr_confidence: float | None
    text: str
    meta: dict


class SearchHit(BaseModel):
    invoice: InvoiceSummary
    filename: str
    score: float | None
    snippet: str | None
    keyword_rank: int | None
    vector_rank: int | None


class SearchOut(BaseModel):
    total: int
    results: list[SearchHit]


class LineItemIn(BaseModel):
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class InvoicePatch(BaseModel):
    fields: dict[str, str | None] = Field(default_factory=dict,
                                          description="Field name -> corrected value as text (null clears it)")
    line_items: list[LineItemIn] | None = Field(default=None, description="Full replacement of the line items")
    approve: bool = Field(default=False, description="Mark the record as reviewed and approved")
    user: str = Field(default="reviewer", max_length=100)


class ReviewItem(BaseModel):
    invoice: InvoiceSummary
    filename: str
    errors: list[ValidationErrorOut]
