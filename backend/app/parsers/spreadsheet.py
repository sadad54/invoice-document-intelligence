"""XLSX / XLS / CSV: one page per sheet, with header-row, encoding and delimiter detection."""

import csv
import io
import re
import time

import pandas as pd
from charset_normalizer import from_bytes

from app.core.errors import DocError, ErrorCode
from app.parsers.base import ParsedPage, ProgressFn, no_progress

# Words that typically appear in an invoice table header row.
HEADER_HINTS = {
    "invoice", "inv", "no", "number", "date", "supplier", "vendor", "seller", "description", "item",
    "qty", "quantity", "unit", "price", "rate", "amount", "total", "subtotal", "tax", "vat", "gst",
    "currency", "customer", "buyer", "line", "due", "po", "sku", "product",
}


def _cell_str(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat() if v == v.normalize() else v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def detect_header_row(rows: list[list[str]], scan: int = 20) -> int:
    """Index of the most header-like row among the first `scan` rows (-1 if none looks like a header)."""
    best, best_score = -1, 0.0
    for i, row in enumerate(rows[:scan]):
        cells = [c for c in row if c]
        if len(cells) < 2:
            continue
        texty = sum(1 for c in cells if not re.fullmatch(r"[-+]?[\d.,\s$€£%]+", c))
        hints = sum(1 for c in cells if set(re.findall(r"[a-z]+", c.lower())) & HEADER_HINTS)
        score = hints * 2 + texty / len(cells)
        if texty / len(cells) >= 0.6 and score > best_score:
            best, best_score = i, score
    return best if best_score >= 2 else -1


def decode_csv(data: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig",):
        try:
            return data.decode(enc), "utf-8"
        except UnicodeDecodeError:
            pass
    match = from_bytes(data).best()
    if match is None:
        raise DocError(ErrorCode.CORRUPT, "Cannot determine CSV text encoding")
    return str(match), match.encoding


def _csv_frames(data: bytes) -> tuple[dict[str, list[list[str]]], dict]:
    text, encoding = decode_csv(data)
    if not text.strip():
        raise DocError(ErrorCode.EMPTY, "CSV is empty")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)]
    return {"Sheet1": rows}, {"encoding": encoding, "delimiter": delim}


def _excel_frames(data: bytes, fmt: str) -> tuple[dict[str, list[list[str]]], dict]:
    engine = "openpyxl" if fmt == "xlsx" else "xlrd"
    try:
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None, engine=engine, dtype=object)
    except Exception as e:  # noqa: BLE001
        msg = str(e).lower()
        if "encrypt" in msg or "password" in msg:
            raise DocError(ErrorCode.ENCRYPTED, "Workbook is password-protected") from e
        raise DocError(ErrorCode.CORRUPT, f"Cannot read workbook: {e}") from e
    out = {}
    for name, df in sheets.items():
        out[str(name)] = [[_cell_str(v) for v in row] for row in df.itertuples(index=False, name=None)]
    return out, {}


def parse_spreadsheet(data: bytes, fmt: str, progress: ProgressFn = no_progress) -> list[ParsedPage]:
    t0 = time.perf_counter()
    sheets, info = _csv_frames(data) if fmt == "csv" else _excel_frames(data, fmt)
    pages: list[ParsedPage] = []
    for name, rows in sheets.items():
        # Drop fully empty rows/columns but remember original row numbers for evidence.
        numbered = [(i + 1, r) for i, r in enumerate(rows) if any(c for c in r)]
        if not numbered:
            continue
        width = max(len(r) for _, r in numbered)
        keep_cols = [j for j in range(width) if any(j < len(r) and r[j] for _, r in numbered)]
        grid = [[r[j] if j < len(r) else "" for j in keep_cols] for _, r in numbered]
        row_numbers = [n for n, _ in numbered]
        h = detect_header_row(grid)
        header = grid[h] if h >= 0 else []
        body = grid[h + 1 :] if h >= 0 else grid
        body_rows = row_numbers[h + 1 :] if h >= 0 else row_numbers

        lines = []
        if header:
            lines.append(" | ".join(header))
        for rn, row in zip(body_rows, body, strict=True):
            lines.append(f"[row {rn}] " + " | ".join(row))
        pages.append(
            ParsedPage(
                page_no=len(pages) + 1,
                text="\n".join(lines),
                method="spreadsheet",
                sheet_name=name,
                processing_ms=int((time.perf_counter() - t0) * 1000),
                meta={"header": header, "rows": body, "row_numbers": body_rows,
                      "header_row": row_numbers[h] if h >= 0 else None, **info},
            )
        )
        progress(len(pages), len(sheets))
    if not pages:
        raise DocError(ErrorCode.EMPTY, "Spreadsheet has no data")
    return pages
