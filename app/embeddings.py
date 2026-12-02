"""Text embeddings. MiniLM runs locally so there is no API key or cost."""

from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Protocol

log = logging.getLogger(__name__)

DIM = 384


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class MiniLMEmbedder:
    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(model_name)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self.model.encode(texts, normalize_embeddings=True).tolist()


class HashEmbedder:
    """Bag-of-words hashed into 384 buckets. Much worse than MiniLM but needs no model
    download, so the tests and the zero-install demo can still do similarity search."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * DIM
            for word in re.findall(r"[a-z0-9']+", text.lower()):
                if len(word) < 3:
                    continue
                h = int(hashlib.md5(word.encode()).hexdigest(), 16)
                vec[h % DIM] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


def get_embedder(name: str = "minilm") -> Embedder:
    if name == "hash":
        return HashEmbedder()
    try:
        return MiniLMEmbedder()
    except Exception as exc:
        log.warning("Could not load MiniLM (%s), falling back to the hash embedder", exc)
        return HashEmbedder()


def ticket_text(subject: str, body: str) -> str:
    return f"{subject}\n{body}"[:2000]
