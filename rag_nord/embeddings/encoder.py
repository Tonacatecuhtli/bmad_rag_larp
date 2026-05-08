"""Multilingual sentence encoder — sole prefix injector for e5-large.

This is the **only** module that prepends ``"passage: "`` or ``"query: "``
to text. All other modules call ``encoder.encode()`` and never touch these
strings directly. Violating this boundary silently degrades retrieval quality.

Usage::

    from rag_nord.embeddings.encoder import encode

    vector = encode(chunk_text, mode="passage")   # corpus ingestion
    vector = encode(query_text, mode="query")     # query time
"""
from __future__ import annotations

import structlog
from sentence_transformers import SentenceTransformer

from config.settings import settings

log = structlog.get_logger()

_model: SentenceTransformer | None = None


def _get_model() -> SentenceTransformer:
    global _model
    if _model is None:
        try:
            _model = SentenceTransformer(settings.EMBEDDING_MODEL)
        except Exception:
            log.exception("encoder.load_failed", model=settings.EMBEDDING_MODEL)
            raise
        log.info("encoder.load", model=settings.EMBEDDING_MODEL)
    return _model


def encode(text: str, mode: str) -> list[float]:
    """Encode *text* with the correct e5 prefix for the given *mode*.

    Args:
        text: Raw text to encode. Must **not** already contain the prefix.
        mode: ``"passage"`` for corpus chunks; ``"query"`` for search queries.

    Returns:
        Embedding vector as a plain ``list[float]``.

    Raises:
        ValueError: If *mode* is not ``"passage"`` or ``"query"``.
    """
    if mode == "passage":
        prefixed = f"passage: {text}"
    elif mode == "query":
        prefixed = f"query: {text}"
    else:
        raise ValueError(
            f"Unknown encode mode {mode!r}. Expected 'passage' or 'query'."
        )
    return _get_model().encode(prefixed).tolist()
