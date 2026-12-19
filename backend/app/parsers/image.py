"""Images (PNG/JPEG/TIFF): every frame of a multi-page TIFF becomes a page, each OCR'd after cleanup."""

import io
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from app.core.config import get_settings
from app.core.errors import DocError, ErrorCode
from app.ocr.engine import get_ocr_engine
from app.parsers.base import ParsedPage, ProgressFn, no_progress

Image.MAX_IMAGE_PIXELS = 200_000_000  # guard against decompression bombs


def _frames(data: bytes) -> list[np.ndarray]:
    try:
        img = Image.open(io.BytesIO(data))
        frames = []
        for frame in ImageSequence.Iterator(img):
            f = ImageOps.exif_transpose(frame.copy()).convert("L")
            frames.append(np.asarray(f))
        return frames
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as e:
        raise DocError(ErrorCode.CORRUPT, f"Cannot decode image: {e}") from e
    except Image.DecompressionBombError as e:
        raise DocError(ErrorCode.TOO_LARGE, "Image dimensions too large") from e


def frame_count(data: bytes) -> int:
    return len(_frames(data))


def parse_image(data: bytes, progress: ProgressFn = no_progress) -> list[ParsedPage]:
    frames = _frames(data)
    if not frames:
        raise DocError(ErrorCode.EMPTY, "Image has no frames")
    engine = get_ocr_engine()
    total = len(frames)

    def ocr_one(item: tuple[int, np.ndarray]) -> ParsedPage:
        i, arr = item
        t0 = time.perf_counter()
        res = engine.recognize(arr)
        return ParsedPage(i + 1, res.text, "ocr", ocr_confidence=res.confidence,
                          processing_ms=int((time.perf_counter() - t0) * 1000), meta=res.meta)

    pages = []
    with ThreadPoolExecutor(max_workers=get_settings().page_workers) as pool:
        for n, page in enumerate(pool.map(ocr_one, enumerate(frames)), start=1):
            pages.append(page)
            progress(n, total)
    if not any(p.text.strip() for p in pages):
        raise DocError(ErrorCode.EMPTY, "No text recognised in image")
    return pages
