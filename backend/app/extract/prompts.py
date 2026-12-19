"""Prompts. Kept in one file so they are easy to review and are logged in PROMPTS.md."""

EXTRACT_SYSTEM = """You extract invoice data from document text for an accounts-payable system.

Rules:
1. Use ONLY information present in the text. Never guess, infer, compute or fill in a value.
   If a field is not printed in the text, return value null, evidence null, page null, confidence 0.
2. "value" is the value exactly as printed (keep the original date format, currency symbol and
   number formatting). Do not convert or reformat.
3. "evidence" is a short verbatim snippet copied character-for-character from the text that
   contains the value, e.g. the whole line "Invoice No: INV-1001". Do not paraphrase.
4. "page" is the number from the === PAGE n === marker above the evidence.
5. supplier_name is the company that ISSUED the invoice (seller), not the customer.
6. Do not compute totals or tax. If subtotal is not printed, it is null.
7. line_items: one entry per printed line item, in order. "evidence" is the full printed line.
   Skip subtotal/tax/total rows. If there are no line items, return an empty list.
8. confidence: 0.9-1.0 when the value is clearly labelled, 0.5-0.8 when you had to choose between
   candidates or the text is garbled (OCR), below 0.5 when unsure."""

EXTRACT_USER = """Extract the invoice in this document text.

{pages}"""

BOUNDARY_SYSTEM = """You split a long PDF into separate invoices. Given the end of the previous page and the
start of the current page, decide whether the current page STARTS A NEW invoice or CONTINUES the
previous one. New invoices usually begin with a supplier header, an "Invoice" title, a new invoice
number or date. Continuations usually have more line items, "continued", or only totals."""

BOUNDARY_USER = """PREVIOUS PAGE (end):
{prev}

CURRENT PAGE (start):
{curr}"""

COLUMNS_SYSTEM = """You map spreadsheet column headers to invoice fields. For each target field return the
exact header string from the list that holds it, or null if no column matches. Never invent a header
that is not in the list. Use each header at most once."""

COLUMNS_USER = """Headers: {headers}

Sample rows:
{rows}"""


def format_pages(pages: list[tuple[int, str]], max_chars: int) -> str:
    """Join page texts with page markers; if too long, keep the start and end (header and totals)."""
    blocks = [f"=== PAGE {no} ===\n{text}" for no, text in pages]
    joined = "\n\n".join(blocks)
    if len(joined) <= max_chars:
        return joined
    head = joined[: int(max_chars * 0.6)]
    tail = joined[-int(max_chars * 0.4) :]
    return head + "\n\n[... middle pages omitted for length ...]\n\n" + tail
