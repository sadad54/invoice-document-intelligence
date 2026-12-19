"""File type detection from magic bytes. The extension is only used to check it agrees with the content."""

import io
import zipfile
from dataclasses import dataclass
from pathlib import PurePath

from app.core.errors import DocError, ErrorCode

ALLOWED_EXTENSIONS = {
    ".pdf": "pdf",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".tif": "image",
    ".tiff": "image",
    ".xlsx": "spreadsheet",
    ".xls": "spreadsheet",
    ".csv": "spreadsheet",
}

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


@dataclass(frozen=True)
class FileType:
    kind: str  # pdf | image | spreadsheet
    mime: str
    fmt: str  # pdf | png | jpeg | tiff | xlsx | xls | csv


def safe_filename(name: str) -> str:
    """Strip any path components and control characters a client may send."""
    base = PurePath(name.replace("\\", "/")).name
    cleaned = "".join(c for c in base if c.isprintable() and c not in '<>:"|?*').strip()
    return cleaned[:255] or "upload"


def check_extension(filename: str) -> str:
    ext = PurePath(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocError(ErrorCode.UNSUPPORTED, f"File extension '{ext or '(none)'}' is not allowed")
    return ext


def _looks_like_text(data: bytes) -> bool:
    sample = data[:4096]
    if b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError:
        # Latin-1/CP1252 CSVs: accept if mostly printable
        printable = sum(32 <= b < 127 or b in (9, 10, 13) or b >= 160 for b in sample)
        return printable / max(len(sample), 1) > 0.9


def sniff(data: bytes, filename: str) -> FileType:
    if not data:
        raise DocError(ErrorCode.EMPTY, "File is empty")
    ext = check_extension(filename)
    head = data[:16]

    if head.startswith(b"%PDF"):
        detected = FileType("pdf", "application/pdf", "pdf")
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = FileType("image", "image/png", "png")
    elif head.startswith(b"\xff\xd8\xff"):
        detected = FileType("image", "image/jpeg", "jpeg")
    elif head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        detected = FileType("image", "image/tiff", "tiff")
    elif head.startswith(b"PK\x03\x04"):
        try:
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        except zipfile.BadZipFile as e:
            raise DocError(ErrorCode.CORRUPT, "Damaged ZIP container") from e
        if not any(n.startswith("xl/") for n in names):
            raise DocError(ErrorCode.UNSUPPORTED, "ZIP file is not an Excel workbook")
        detected = FileType(
            "spreadsheet", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
        )
    elif head.startswith(OLE_MAGIC):
        # An OLE container is either a legacy .xls or a password-protected .xlsx (EncryptedPackage).
        if b"E\x00n\x00c\x00r\x00y\x00p\x00t\x00e\x00d\x00P\x00a\x00c\x00k\x00a\x00g\x00e" in data:
            raise DocError(ErrorCode.ENCRYPTED, "Workbook is password-protected")
        detected = FileType("spreadsheet", "application/vnd.ms-excel", "xls")
    elif ext == ".csv" and _looks_like_text(data):
        detected = FileType("spreadsheet", "text/csv", "csv")
    else:
        raise DocError(ErrorCode.UNSUPPORTED, "Unrecognised or unsupported file content")

    if ALLOWED_EXTENSIONS[ext] != detected.kind:
        raise DocError(
            ErrorCode.UNSUPPORTED,
            f"Extension '{ext}' does not match the file content (detected {detected.fmt})",
        )
    return detected
