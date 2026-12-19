"""Split a multi-page PDF into invoice boundaries before extraction.

Rules decide most pages ("Page 1 of N", invoice number changes). Only pages with no signal go to a
small, cheap LLM classifier, so a 1,000-page PDF costs a handful of classification calls, not 1,000.
"""

import re
from dataclasses import dataclass, field

from app.core.errors import DocError
from app.extract import prompts
from app.extract.llm import LlmClient
from app.extract.normalize import norm_invoice_number
from app.extract.schema import BOUNDARY_SCHEMA

PAGE_OF = re.compile(r"\bpage\s*(\d{1,4})\s*(?:of|/)\s*(\d{1,4})\b", re.IGNORECASE)
INV_NO = re.compile(r"invoice\s*(?:no\.?|number|num|#)\s*[:#.]?\s*([A-Z0-9][A-Z0-9\-/_.]{1,30})", re.IGNORECASE)
TITLE = re.compile(r"\b(?:tax\s+)?invoice\b", re.IGNORECASE)
CONTINUED = re.compile(r"\bcontinued\b|\bcont'?d\b", re.IGNORECASE)


@dataclass
class PageSignals:
    page_no: int
    page_of: tuple[int, int] | None
    invoice_no: str | None
    has_title: bool
    continued: bool
    empty: bool


@dataclass
class Segment:
    pages: list[int]
    invoice_no: str | None = None
    decisions: list[dict] = field(default_factory=list)

    @property
    def start(self) -> int:
        return self.pages[0]

    @property
    def end(self) -> int:
        return self.pages[-1]


def signals(page_no: int, text: str) -> PageSignals:
    head = text[:1500]
    m = PAGE_OF.search(text)
    n = INV_NO.search(head)
    return PageSignals(
        page_no=page_no,
        page_of=(int(m.group(1)), int(m.group(2))) if m else None,
        invoice_no=norm_invoice_number(n.group(1)) if n else None,
        has_title=bool(TITLE.search(head[:400])),
        continued=bool(CONTINUED.search(head[:300])),
        empty=not text.strip(),
    )


def decide(sig: PageSignals, current: Segment | None, current_len: int) -> tuple[bool | None, str]:
    """True = new invoice, False = continuation, None = ambiguous."""
    if current is None:
        return True, "first page"
    if sig.empty:
        return False, "empty page attached to current"
    if sig.page_of:
        k, n = sig.page_of
        if k == 1:
            return True, f"page 1 of {n}"
        return False, f"page {k} of {n}"
    if sig.invoice_no and current.invoice_no:
        if sig.invoice_no != current.invoice_no:
            return True, "invoice number changed"
        return False, "same invoice number"
    if sig.continued:
        return False, "'continued' marker"
    if sig.invoice_no and not current.invoice_no:
        return True, "invoice number on a page after one without"
    return None, "no signal"


def segment_pages(pages: list[tuple[int, str]], llm: LlmClient | None) -> list[Segment]:
    segments: list[Segment] = []
    current: Segment | None = None
    prev_text = ""
    for page_no, text in pages:
        sig = signals(page_no, text)
        new, reason = decide(sig, current, len(current.pages) if current else 0)
        if new is None:
            new, reason = _classify(llm, prev_text, text, sig)
        if new:
            current = Segment(pages=[page_no], invoice_no=sig.invoice_no)
            segments.append(current)
        else:
            current.pages.append(page_no)
            current.invoice_no = current.invoice_no or sig.invoice_no
        current.decisions.append({"page": page_no, "new": new, "reason": reason})
        prev_text = text
    return segments


def _classify(llm: LlmClient | None, prev: str, curr: str, sig: PageSignals) -> tuple[bool, str]:
    if llm is None:
        return sig.has_title, "rule fallback: invoice title" if sig.has_title else "rule fallback: continuation"
    try:
        out = llm.complete_json(
            prompts.BOUNDARY_SYSTEM,
            prompts.BOUNDARY_USER.format(prev=prev[-800:], curr=curr[:800]),
            BOUNDARY_SCHEMA, "page_boundary", role="classify",
        )
        return bool(out.get("starts_new_invoice")), f"llm ({out.get('confidence', 0):.2f}): {out.get('reason', '')}"[:200]
    except DocError:
        return sig.has_title, "llm failed, rule fallback"
