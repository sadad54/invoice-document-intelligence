"""Rule-based (regex) invoice extractor.

Used as the offline `mock` LLM provider (tests, no API key) and as the baseline in the evaluation,
so the report can show what the LLM adds over plain rules.
"""

import re

from app.extract.schema import HEADER_FIELDS

NUM = r"[-(]?[$€£₹৳]?\s?\d[\d,]*(?:\.\d+)?\)?"
DATE = r"(\d{4}-\d{2}-\d{2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{4}|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4})"

LABELS = {
    "invoice_number": re.compile(r"invoice\s*(?:no\.?|number|num|#)\s*[:#.]?\s*([A-Z0-9][A-Z0-9\-/_.]{1,30})", re.IGNORECASE),
    "invoice_date": re.compile(r"(?:invoice\s*date|date\s*of\s*issue|issue\s*date|^date)\s*[:.]?\s*" + DATE, re.IGNORECASE | re.MULTILINE),
    "due_date": re.compile(r"due\s*date\s*[:.]?\s*" + DATE, re.IGNORECASE),
    "buyer_name": re.compile(r"(?:bill(?:ed)?\s*to|customer|sold\s*to)\s*[:.]?\s*([^\n]+)", re.IGNORECASE),
    "currency": re.compile(r"currency\s*[:.]?\s*([A-Z]{3}|[$€£₹৳])", re.IGNORECASE),
}
AMOUNT_LINES = {
    "subtotal": re.compile(r"^\s*sub\s*-?\s*total\b", re.IGNORECASE),
    "tax": re.compile(r"^\s*(?:total\s+)?(?:tax|vat|gst|sales\s*tax)\b", re.IGNORECASE),
    "total": re.compile(r"^\s*(?:grand\s*)?total\b(?!\s*tax)|amount\s*due|balance\s*due", re.IGNORECASE),
}
LINE_ITEM = re.compile(
    rf"^\s*(?P<desc>[A-Za-z][^\n]*?)\s{{2,}}(?P<qty>\d+(?:\.\d+)?)\s+(?P<price>{NUM})\s+(?P<amount>{NUM})\s*$"
)
PAGE_MARK = re.compile(r"^=== PAGE (\d+) ===$")


def _empty() -> dict:
    return {"value": None, "confidence": 0.0, "evidence": None, "page": None}


def _hit(value: str, line: str, page: int | None, conf: float = 0.7) -> dict:
    return {"value": value.strip(), "confidence": conf, "evidence": line.strip(), "page": page}


def extract_rules(text: str) -> dict:
    """text uses '=== PAGE n ===' markers, as produced by prompts.format_pages."""
    out: dict = {f: _empty() for f in HEADER_FIELDS}
    items = []
    page = 1
    first_line = None
    for raw in text.splitlines():
        m = PAGE_MARK.match(raw.strip())
        if m:
            page = int(m.group(1))
            continue
        line = raw.rstrip()
        if not line.strip():
            continue
        if first_line is None and not re.search(r"invoice|page", line, re.IGNORECASE):
            first_line = (line, page)
        for field, rx in LABELS.items():
            if out[field]["value"] is None and (mm := rx.search(line)):
                out[field] = _hit(mm.group(1), line, page)
        for field, rx in AMOUNT_LINES.items():
            if out[field]["value"] is None and rx.search(line) and not (
                field == "total" and AMOUNT_LINES["subtotal"].search(line)
            ):
                nums = re.findall(NUM, line.split(":", 1)[-1])
                if nums:
                    out[field] = _hit(nums[-1], line, page)
        if (mm := LINE_ITEM.match(line)) and not re.search(r"total|tax|vat|qty|quantity", mm.group("desc"),
                                                              re.IGNORECASE):
            items.append({
                "description": mm.group("desc").strip(), "quantity": mm.group("qty"),
                "unit_price": mm.group("price").strip(), "amount": mm.group("amount").strip(),
                "evidence": line.strip(), "page": page, "confidence": 0.7,
            })
    if first_line:
        out["supplier_name"] = _hit(first_line[0], first_line[0], first_line[1], 0.5)
    if out["currency"]["value"] is None:
        for sym in "$€£₹৳":
            if sym in text:
                out["currency"] = _hit(sym, sym, None, 0.4)
                break
    out["line_items"] = items
    return out


def classify_boundary_rules(prev: str, curr: str) -> dict:
    new = bool(re.search(r"\binvoice\b", curr[:400], re.IGNORECASE))
    return {"starts_new_invoice": new, "confidence": 0.5, "reason": "rule: 'invoice' in page header"}
