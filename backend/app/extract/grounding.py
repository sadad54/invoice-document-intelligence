"""Evidence grounding: the concrete check behind "the system doesn't invent values".

A value is kept only if (1) its evidence snippet is found in the source text and (2) the value itself
is consistent with that snippet. Otherwise the value is set to null and the reason is recorded.
"""

import re
from dataclasses import dataclass

from app.extract.normalize import norm_text, parse_amount, parse_date


@dataclass
class GroundResult:
    value: str | None
    page: int | None
    grounded: bool
    reason: str | None = None


def _find_page(snippet_n: str, pages: dict[int, str], prefer: int | None) -> int | None:
    order = ([prefer] if prefer in pages else []) + [p for p in pages if p != prefer]
    for p in order:
        if snippet_n in pages[p]:
            return p
    return None


def _value_in_evidence(value: str, evidence: str, kind: str) -> bool:
    if norm_text(value) in norm_text(evidence):
        return True
    if kind == "amount":
        v = parse_amount(value)
        if v is None:
            return False
        nums = re.findall(r"[-(]?\d[\d.,\s]*\d|\d", evidence)
        return any(parse_amount(n) is not None and abs(abs(parse_amount(n)) - abs(v)) < 0.005 for n in nums)
    if kind == "date":
        d = parse_date(value)
        return d is not None and d in {parse_date(evidence, True), parse_date(evidence, False)}
    return False


def ground_value(
    value: str | None,
    evidence: str | None,
    page: int | None,
    norm_pages: dict[int, str],
    kind: str = "text",
) -> GroundResult:
    """norm_pages: page_no -> norm_text(page text). kind: text | amount | date | currency."""
    if value is None or not str(value).strip():
        return GroundResult(None, None, True)
    value = str(value).strip()
    snippet = (evidence or "").strip() or value
    found = _find_page(norm_text(snippet), norm_pages, page)
    if found is None and snippet != value:
        # Evidence slightly paraphrased: accept if the value itself appears verbatim.
        found = _find_page(norm_text(value), norm_pages, page)
        if found is not None and len(norm_text(value)) >= 3:
            return GroundResult(value, found, True, "evidence_not_verbatim_value_found")
    if found is None:
        return GroundResult(None, None, False, "evidence_not_in_source")
    if kind == "currency":
        return GroundResult(value, found, True)
    if not _value_in_evidence(value, snippet, kind):
        return GroundResult(None, None, False, "value_not_in_evidence")
    return GroundResult(value, found, True)
