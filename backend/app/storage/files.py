"""Content-addressed file storage: originals are stored once, under their SHA-256 hash."""

import hashlib
from pathlib import Path

from app.core.config import get_settings


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _path_for(sha256: str) -> Path:
    root = Path(get_settings().storage_dir)
    return root / sha256[:2] / sha256


def save(data: bytes) -> str:
    digest = sha256_bytes(data)
    path = _path_for(digest)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)  # atomic on the same filesystem
    return digest


def load(sha256: str) -> bytes:
    return _path_for(sha256).read_bytes()


def exists(sha256: str) -> bool:
    return _path_for(sha256).exists()
