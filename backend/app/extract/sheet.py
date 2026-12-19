"""Spreadsheet extraction: map columns by rules first, ask the LLM only when headers are ambiguous.

Rows are grouped into invoices by invoice number (one row per line item, header fields repeated, is the
usual export layout). Evidence is the cell itself: "Sheet!row N" plus the cell text, so it's exact.
Sheets with no table header (form-style invoices) fall back to text extraction on the sheet text.
"""

import re
from collections import OrderedDict

from app.core.errors import DocError
from app.extract import prompts
from app.extract.extractor import InvoiceDraft, LineDraft, build_field
from app.extract.llm import LlmClient
from app.extract.normalize import norm_invoice_number, parse_amount
from app.extract.schema import CANONICAL_COLUMNS, HEADER_FIELDS, column_mapping_schema

SYNONYMS: dict[str, list[str]] = {
    "invoice_number": ["invoice no", "invoice number", "invoice #", "invoice id", "inv no", "inv #", "invoice",
                       "bill no", "document no", "doc no", "reference"],
    "invoice_date": ["invoice date", "date", "issue date", "inv date", "bill date", "document date"],
    "due_date": ["due date", "payment due", "due"],
    "supplier_name": ["supplier", "vendor", "seller", "supplier name", "vendor name", "company", "from"],
    "buyer_name": ["customer", "buyer", "bill to", "client", "customer name", "sold to"],
    "currency": ["currency", "ccy", "curr"],
    "description": ["description", "item", "item description", "product", "service", "details", "line item"],
    "quantity": ["qty", "quantity", "units", "qty."],
    "unit_price": ["unit price", "price", "rate", "unit cost", "price per unit", "unit rate"],
    "amount": ["amount", "line total", "line amount", "net amount", "extended price", "value"],
    "subtotal": ["subtotal", "sub total", "sub-total", "net total"],
    "tax": ["tax", "vat", "gst", "tax amount", "vat amount", "sales tax"],
    "total": ["total", "grand total", "invoice total", "total amount", "amount due", "gross total"],
}


def _clean(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9#]+", " ", h.lower())).strip()


def map_columns_rules(header: list[str]) -> dict[str, int]:
    """Exact synonym matches first, then containment; each column used once."""
    cleaned = [_clean(h) for h in header]
    mapping: dict[str, int] = {}
    used: set[int] = set()
    for exact in (True, False):
        for field, syns in SYNONYMS.items():
            if field in mapping:
                continue
            for i, h in enumerate(cleaned):
                if i in used or not h:
                    continue
                hit = h in syns if exact else any(len(s) > 3 and s in h for s in syns)
                if hit:
                    mapping[field] = i
                    used.add(i)
                    break
    return mapping


def is_ambiguous(mapping: dict[str, int], header: list[str]) -> bool:
    has_money = any(k in mapping for k in ("total", "amount"))
    unmapped = [h for i, h in enumerate(header) if h and i not in mapping.values()]
    return "invoice_number" not in mapping or not has_money or len(unmapped) > len(header) / 2


def map_columns_llm(header: list[str], rows: list[list[str]], llm: LlmClient) -> dict[str, int]:
    sample = "\n".join(" | ".join(r) for r in rows[:5])
    out = llm.complete_json(prompts.COLUMNS_SYSTEM,
                            prompts.COLUMNS_USER.format(headers=header, rows=sample),
                            column_mapping_schema(), "column_mapping", role="classify")
    mapping: dict[str, int] = {}
    for field in CANONICAL_COLUMNS:
        name = out.get(field)
        if name and name in header and header.index(name) not in mapping.values():  # grounded: header must exist
            mapping[field] = header.index(name)
    return mapping


def extract_sheet(page_no: int, sheet_name: str, meta: dict, llm: LlmClient | None) -> list[InvoiceDraft] | None:
    """Returns None when the sheet isn't a table (caller falls back to text extraction)."""
    header: list[str] = meta.get("header") or []
    rows: list[list[str]] = meta.get("rows") or []
    row_numbers: list[int] = meta.get("row_numbers") or []
    if not header or not rows:
        return None
    mapping = map_columns_rules(header)
    method = "rules"
    if is_ambiguous(mapping, header) and llm is not None:
        try:
            llm_map = map_columns_llm(header, rows, llm)
            if llm_map:
                mapping = {**llm_map, **{k: v for k, v in mapping.items() if v not in llm_map.values()}}
                method = "rules+llm"
        except DocError:
            pass
    if "invoice_number" not in mapping and "total" not in mapping and "amount" not in mapping:
        return None
    conf = 1.0 if method == "rules" else 0.85

    def cell(row: list[str], field: str) -> str | None:
        i = mapping.get(field)
        return row[i].strip() or None if i is not None and i < len(row) else None

    groups: "OrderedDict[str, list[tuple[int, list[str]]]]" = OrderedDict()
    for rn, row in zip(row_numbers, rows, strict=True):
        if not any(row):
            continue
        key = norm_invoice_number(cell(row, "invoice_number")) or f"row-{rn}"
        groups.setdefault(key, []).append((rn, row))

    drafts = []
    for _, grp in groups.items():
        fields = {}
        for name in HEADER_FIELDS:
            val, rn_hit = None, None
            for rn, row in grp:
                if (v := cell(row, name)) is not None:
                    val, rn_hit = v, rn
                    break
            evidence = f"{sheet_name}!row {rn_hit}: {header[mapping[name]]} = {val}" if val else None
            fields[name] = build_field(name, val, conf if val else 0.0, evidence, page_no if val else None, True)
        items = []
        for rn, row in grp:
            desc, qty, price, amt = (cell(row, f) for f in ("description", "quantity", "unit_price", "amount"))
            if not any((desc, qty, price, amt)):
                continue
            items.append(LineDraft(desc, parse_amount(qty), parse_amount(price), parse_amount(amt),
                                   {"text": f"{sheet_name}!row {rn}", "page": page_no, "confidence": conf}))
        # Single-row invoices often have only a total column; treat 'amount' as total when no total column.
        if fields["total"]["value"] is None and "total" not in mapping and len(grp) == 1 and items:
            a = items[0]
            if a.amount is not None:
                fields["total"] = build_field("total", str(a.amount), conf, f"{sheet_name}!row {grp[0][0]}",
                                              page_no, True)
        drafts.append(InvoiceDraft(
            page_start=page_no, page_end=page_no, fields=fields, line_items=items, sheet_name=sheet_name,
            meta={"provider": "spreadsheet", "column_mapping": {k: header[v] for k, v in mapping.items()},
                  "mapping_method": method, "rows": [rn for rn, _ in grp], "ungrounded": []},
        ))
    return drafts
