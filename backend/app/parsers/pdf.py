"""PDF parsing, decided per page: use the text layer when it has enough text, otherwise render and OCR."""

import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pymupdf

from app.core.config import get_settings
from app.core.errors import DocError, ErrorCode
from app.ocr.engine import get_ocr_engine
from app.parsers.base import ParsedPage, ProgressFn, no_progress


def open_pdf(data: bytes) -> pymupdf.Document:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:
        raise DocError(ErrorCode.CORRUPT, f"Cannot open PDF: {e}") from e
    if doc.needs_pass and not doc.authenticate(""):
        raise DocError(ErrorCode.ENCRYPTED, "PDF is password-protected")
    if doc.page_count == 0:
        raise DocError(ErrorCode.EMPTY, "PDF has no pages")
    return doc


def page_count(data: bytes) -> int:
    return open_pdf(data).page_count


def layout_text(page: pymupdf.Page) -> str:
    """Rebuild visual lines from word boxes so table rows stay on one line ("Item  2  4.50  9.00").
    Plain get_text() emits each table cell as its own line, which breaks row-level evidence."""
    words = page.get_text("words", sort=True)
    if not words:
        return ""
    words.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[list] = []
    for w in words:
        yc = (w[1] + w[3]) / 2
        height = max(w[3] - w[1], 1)
        if lines and abs(lines[-1][0] - yc) < height * 0.5:
            lines[-1][1].append(w)
        else:
            lines.append([yc, [w]])
    out = []
    for _, ws in lines:
        ws.sort(key=lambda w: w[0])
        parts, prev_x1 = [], None
        for w in ws:
            if prev_x1 is not None:
                parts.append("  " if w[0] - prev_x1 > 6 else " ")
            parts.append(w[4])
            prev_x1 = w[2]
        out.append("".join(parts))
    return "\n".join(out)


def _render(page: pymupdf.Page, dpi: int) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)


def parse_pdf(data: bytes, progress: ProgressFn = no_progress) -> list[ParsedPage]:
    s = get_settings()
    doc = open_pdf(data)
    total = doc.page_count
    results: dict[int, ParsedPage] = {}
    to_ocr: list[int] = []
    done = 0

    # Pass 1: text layer (fast, sequential; a PyMuPDF document is not thread-safe).
    for i in range(total):
        t0 = time.perf_counter()
        try:
            text = layout_text(doc[i]).strip()
        except Exception as e:  # noqa: BLE001 - one damaged page shouldn't sink the file
            text = ""
            results[i] = ParsedPage(i + 1, "", "text_layer", meta={"error": f"page unreadable: {e}"})
        if len(text) >= s.min_text_layer_chars:
            results[i] = ParsedPage(i + 1, text, "text_layer", processing_ms=int((time.perf_counter() - t0) * 1000))
            done += 1
            if done % 25 == 0:
                progress(done, total)
        elif i not in results:
            to_ocr.append(i)
    progress(done, total)

    # Pass 2: OCR the scanned pages. Render sequentially in small batches (bounded memory),
    # recognise in a thread pool (ONNX Runtime releases the GIL).
    engine = get_ocr_engine()
    batch = max(1, s.page_workers * 2)

    def ocr_one(item: tuple[int, np.ndarray, float]) -> ParsedPage:
        idx, img, render_ms = item
        t0 = time.perf_counter()
        res = engine.recognize(img)
        ms = int((time.perf_counter() - t0) * 1000 + render_ms)
        return ParsedPage(idx + 1, res.text, "ocr", ocr_confidence=res.confidence, processing_ms=ms, meta=res.meta)

    with ThreadPoolExecutor(max_workers=s.page_workers) as pool:
        for start in range(0, len(to_ocr), batch):
            rendered = []
            for idx in to_ocr[start : start + batch]:
                t0 = time.perf_counter()
                try:
                    img = _render(doc[idx], s.ocr_dpi)
                except Exception as e:  # noqa: BLE001
                    results[idx] = ParsedPage(idx + 1, "", "ocr", meta={"error": f"render failed: {e}"})
                    done += 1
                    continue
                rendered.append((idx, img, (time.perf_counter() - t0) * 1000))
            for page in pool.map(ocr_one, rendered):
                results[page.page_no - 1] = page
                done += 1
                progress(done, total)

    pages = [results[i] for i in range(total)]
    if not any(p.text.strip() for p in pages):
        raise DocError(ErrorCode.EMPTY, "No text found on any page (blank or unreadable scan)")
    return pages
