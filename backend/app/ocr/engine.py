"""OCR engine behind a small interface.

RapidOCR runs the PaddleOCR detection/recognition models on ONNX Runtime: PaddleOCR-level accuracy,
installed with pip, no system packages, CPU only. One engine instance per thread.
"""

import threading
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from app.core.errors import DocError, ErrorCode
from app.ocr import preprocess


@dataclass
class OcrResult:
    text: str
    confidence: float  # mean word/line confidence, 0..1
    meta: dict


class OcrEngine(Protocol):
    def recognize(self, img: np.ndarray) -> OcrResult: ...


def _lines_in_reading_order(boxes: list) -> list[tuple[str, float]]:
    """Group detected text boxes into lines (by vertical overlap) and sort left to right."""
    items = []
    for box, text, score in boxes:
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        items.append({"y0": min(ys), "y1": max(ys), "x": min(xs), "text": text, "score": float(score)})
    items.sort(key=lambda i: (i["y0"], i["x"]))
    lines: list[list[dict]] = []
    for it in items:
        if lines:
            last = lines[-1]
            ly0 = min(i["y0"] for i in last)
            ly1 = max(i["y1"] for i in last)
            overlap = min(ly1, it["y1"]) - max(ly0, it["y0"])
            if overlap > 0.5 * min(ly1 - ly0, it["y1"] - it["y0"]):
                last.append(it)
                continue
        lines.append([it])
    out = []
    for line in lines:
        line.sort(key=lambda i: i["x"])
        out.append(("  ".join(i["text"] for i in line), sum(i["score"] for i in line) / len(line)))
    return out


class RapidOcrEngine:
    """One shared ONNX session, one inference at a time.

    ONNX Runtime already uses every core inside a single inference, so parallel sessions add memory
    (each ~300-500 MB on a full page) without adding throughput; on an 8 GB machine they caused
    allocation failures. Page rendering and preprocessing still run in parallel around this lock.
    """

    _lock = threading.Lock()
    _eng = None

    # Detection runs on the page scaled so its longer side is at most this many pixels.
    DET_MAX_SIDE = 1600

    def _engine(self):
        if RapidOcrEngine._eng is None:
            from rapidocr_onnxruntime import RapidOCR

            RapidOcrEngine._eng = RapidOCR(det_limit_side_len=self.DET_MAX_SIDE, det_limit_type="max")
        return RapidOcrEngine._eng

    def _run(self, img: np.ndarray) -> tuple[str, float, int]:
        with self._lock:
            result, _ = self._engine()(img)
        if not result:
            return "", 0.0, 0
        lines = _lines_in_reading_order(result)
        conf = sum(c for _, c in lines) / len(lines)
        return "\n".join(t for t, _ in lines), conf, len(result)

    def recognize(self, img: np.ndarray) -> OcrResult:
        try:
            if preprocess.to_gray(img).std() < 2.0:  # blank page: nothing to read, don't run the model
                return OcrResult(text="", confidence=0.0, meta={"blank": True})
            gray, meta = preprocess.clean(img)
            text, conf, n = self._run(gray)
            meta["variant"] = "gray"
            # Low confidence on a noisy scan: retry on the adaptively thresholded image, keep the better one.
            if conf < 0.85:
                text2, conf2, n2 = self._run(preprocess.binarize(gray))
                if conf2 > conf and n2 >= 0.8 * n:
                    text, conf, n = text2, conf2, n2
                    meta["variant"] = "binarized"
            meta["boxes"] = n
            return OcrResult(text=text, confidence=round(conf, 4), meta=meta)
        except DocError:
            raise
        except Exception as e:
            raise DocError(ErrorCode.OCR_FAILED, f"OCR failed: {e}") from e


_default: OcrEngine | None = None


def get_ocr_engine() -> OcrEngine:
    global _default
    if _default is None:
        _default = RapidOcrEngine()
    return _default


def set_ocr_engine(engine: OcrEngine | None) -> None:
    """Test hook."""
    global _default
    _default = engine
