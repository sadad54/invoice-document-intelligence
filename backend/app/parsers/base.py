from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class ParsedPage:
    page_no: int  # 1-based
    text: str
    method: str  # text_layer | ocr | spreadsheet
    ocr_confidence: float | None = None
    sheet_name: str | None = None
    processing_ms: int | None = None
    meta: dict = field(default_factory=dict)


# Called after each page finishes: (pages_done, pages_total)
ProgressFn = Callable[[int, int], None]


def no_progress(done: int, total: int) -> None:
    return None
