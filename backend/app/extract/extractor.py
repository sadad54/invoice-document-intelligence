"""Turn the pages of one invoice into a grounded, normalised draft record."""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import ValidationError as PydanticValidationError

from app.core.config import get_settings
from app.core.errors import DocError, ErrorCode
from app.extract import prompts
from app.extract.grounding import ground_value
from app.extract.llm import LlmClient
from app.extract.normalize import norm_text, parse_amount, parse_currency, parse_date
from app.extract.schema import (
    AMOUNT_FIELDS,
    DATE_FIELDS,
    HEADER_FIELDS,
    REQUIRED_FIELDS,
    InvoiceExtraction,
    invoice_json_schema,
)


@dataclass
class PageText:
    page_no: int
    text: str
    ocr_confidence: float | None = None


@dataclass
class LineDraft:
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    evidence: dict


@dataclass
class InvoiceDraft:
    page_start: int
    page_end: int
    fields: dict  # name -> {value, normalized, confidence, evidence: {text, page}, grounded, reason}
    line_items: list[LineDraft]
    meta: dict = field(default_factory=dict)
    sheet_name: str | None = None

    def value(self, name: str):
        return self.fields.get(name, {}).get("normalized")

    def raw(self, name: str):
        return self.fields.get(name, {}).get("value")

    @property
    def min_confidence(self) -> float | None:
        confs = [self.fields[f]["confidence"] for f in REQUIRED_FIELDS if self.fields.get(f, {}).get("value")]
        return min(confs) if confs else None


def kind_of(name: str) -> str:
    if name in AMOUNT_FIELDS or name in {"quantity", "unit_price", "amount"}:
        return "amount"
    if name in DATE_FIELDS:
        return "date"
    if name == "currency":
        return "currency"
    return "text"


def normalize_value(name: str, value: str | None):
    if value is None:
        return None
    k = kind_of(name)
    if k == "amount":
        v = parse_amount(value)
        if v is None:
            return None
        return str(v.quantize(Decimal("0.01"))) if name in AMOUNT_FIELDS else str(v)
    if k == "date":
        d = parse_date(value)
        return d.isoformat() if d else None
    if k == "currency":
        return parse_currency(value)
    return value.strip()


def build_field(name: str, value, confidence: float, evidence_text, evidence_page, grounded: bool,
                reason: str | None = None) -> dict:
    return {
        "value": value,
        "normalized": normalize_value(name, value),
        "confidence": round(float(confidence), 3),
        "evidence": {"text": evidence_text, "page": evidence_page},
        "grounded": grounded,
        "reason": reason,
    }


def extract_invoice(pages: list[PageText], llm: LlmClient) -> InvoiceDraft:
    s = get_settings()
    page_text = prompts.format_pages([(p.page_no, p.text) for p in pages], s.llm_max_input_chars)
    raw = llm.complete_json(prompts.EXTRACT_SYSTEM, prompts.EXTRACT_USER.format(pages=page_text),
                            invoice_json_schema(), "invoice_extraction", role="extract")
    try:
        parsed = InvoiceExtraction.model_validate(raw)
    except PydanticValidationError as e:
        raise DocError(ErrorCode.LLM_ERROR, f"Extraction did not match schema: {e.error_count()} errors") from e
    return ground_extraction(parsed, pages, meta={"provider": llm.provider})


_TRAILING_NUM = re.compile(r"\s+[-(]?[$€£₹৳]?\d[\d.,]*\)?\s*$")


def clean_description(desc: str | None, vals: dict) -> str | None:
    """Models sometimes copy a whole table row into the description ("Freight charge  50  87.00  4,350.00").
    Strip trailing number columns, but only when they repeat the quantity / unit price / amount already extracted."""
    if not desc:
        return desc
    known = {parse_amount(vals.get(k)) for k in ("quantity", "unit_price", "amount")} - {None}
    out = desc
    while (m := _TRAILING_NUM.search(out)) and parse_amount(m.group().strip()) in known:
        out = out[: m.start()]
    return out.strip() or desc


def ground_extraction(parsed: InvoiceExtraction, pages: list[PageText], meta: dict) -> InvoiceDraft:
    """Apply grounding to every field and line item; scale confidence by OCR quality."""
    norm_pages = {p.page_no: norm_text(p.text) for p in pages}
    ocr_conf = {p.page_no: p.ocr_confidence for p in pages}
    fields: dict[str, dict] = {}
    ungrounded: list[str] = []

    def scaled(conf: float, page: int | None) -> float:
        oc = ocr_conf.get(page) if page else None
        return conf * min(1.0, oc / 0.9) if oc is not None else conf

    for name in HEADER_FIELDS:
        f = getattr(parsed, name)
        g = ground_value(f.value, f.evidence, f.page, norm_pages, kind_of(name))
        if not g.grounded:
            ungrounded.append(name)
        fields[name] = build_field(
            name, g.value, scaled(f.confidence, g.page) if g.value else 0.0,
            f.evidence if g.value else None, g.page, g.grounded, g.reason,
        )

    items: list[LineDraft] = []
    for li in parsed.line_items:
        page_hint = li.page
        vals = {}
        for n in ("description", "quantity", "unit_price", "amount"):
            g = ground_value(getattr(li, n), li.evidence, page_hint, norm_pages, kind_of(n))
            vals[n] = g.value
            page_hint = g.page or page_hint
            if not g.grounded:
                ungrounded.append(f"line_items.{n}")
        if not any(vals.values()):
            continue
        items.append(LineDraft(
            description=clean_description(vals["description"], vals),
            quantity=parse_amount(vals["quantity"]),
            unit_price=parse_amount(vals["unit_price"]),
            amount=parse_amount(vals["amount"]),
            evidence={"text": li.evidence, "page": page_hint, "confidence": round(scaled(li.confidence, page_hint), 3)},
        ))

    meta = {**meta, "ungrounded": ungrounded}
    return InvoiceDraft(pages[0].page_no, pages[-1].page_no, fields, items, meta)
