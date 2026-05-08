"""Google Gemini embedding helper."""
from __future__ import annotations

import google.genai as genai
from google.genai import types
import numpy as np

from src.config import settings

_MODEL = "gemini-embedding-001"
_client: genai.Client | None = None


def _get_client() -> genai.Client:
    global _client
    if _client is None:
        if not settings.google_api_key:
            raise RuntimeError("GOOGLE_API_KEY is not set in .env")
        _client = genai.Client(api_key=settings.google_api_key)
    return _client


def embed_batch(
    texts: list[str],
    task_type: str | None = None,
) -> list[list[float]]:
    """Return Gemini embeddings for a batch of texts (one API call).

    `task_type` optimizes embeddings for a specific use case:
      - "RETRIEVAL_QUERY"    → for the search query side
      - "RETRIEVAL_DOCUMENT" → for the document/corpus side
      - None                 → generic (backward compat)
    """
    client = _get_client()
    config = types.EmbedContentConfig(task_type=task_type) if task_type else None
    resp = client.models.embed_content(model=_MODEL, contents=texts, config=config)
    return [list(e.values) for e in resp.embeddings]


def embed_text(text: str, task_type: str | None = None) -> list[float]:
    return embed_batch([text], task_type=task_type)[0]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    va = np.array(a, dtype=np.float32)
    vb = np.array(b, dtype=np.float32)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom == 0.0:
        return 0.0
    return float(np.dot(va, vb) / denom)
