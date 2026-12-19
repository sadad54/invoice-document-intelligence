"""Text embeddings (384-dim). fastembed runs bge-small-en-v1.5 on ONNX locally: no API key, no PyTorch.
The `hash` backend is a deterministic hashing-trick embedding for tests and offline runs."""

import hashlib
import re
import threading
from functools import lru_cache

import numpy as np

from app.core.config import get_settings

_lock = threading.Lock()


@lru_cache
def _fastembed_model():
    from fastembed import TextEmbedding

    s = get_settings()
    return TextEmbedding(s.embedding_model, cache_dir=str(s.model_cache_dir))


def _hash_embed(text: str, dim: int) -> list[float]:
    vec = np.zeros(dim, dtype=np.float32)
    for tok in re.findall(r"[a-z0-9]+", text.lower()):
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        vec[h % dim] += 1.0 if (h >> 64) & 1 else -1.0
    n = np.linalg.norm(vec)
    return (vec / n).tolist() if n else vec.tolist()


def embed(texts: list[str], is_query: bool = False) -> list[list[float]]:
    s = get_settings()
    if not texts:
        return []
    if s.embedding_backend == "hash":
        return [_hash_embed(t, s.embedding_dim) for t in texts]
    model = _fastembed_model()
    with _lock:  # one ONNX session shared across threads
        if is_query:
            vecs = list(model.query_embed(texts))
        else:
            vecs = list(model.passage_embed(texts, batch_size=32))
    return [v.tolist() for v in vecs]
