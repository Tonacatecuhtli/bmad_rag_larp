"""Chroma vector index — sole owner of data/chroma/.

This is the **only** module that reads or writes the Chroma collection.
All other modules call the public functions here and never import chromadb directly.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import chromadb
import structlog

from config.settings import settings

log = structlog.get_logger()

CHROMA_DIR = Path("data/chroma")

_collection: chromadb.api.models.Collection.Collection | None = None


def _get_collection() -> Any:
    global _collection
    if _collection is None:
        CHROMA_DIR.mkdir(parents=True, exist_ok=True)
        client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        _collection = client.get_or_create_collection(
            name=settings.CHROMA_COLLECTION_NAME,
            metadata={"hnsw:space": settings.CHROMA_DISTANCE_FN},
        )
        log.info("chroma.open",
                 collection=settings.CHROMA_COLLECTION_NAME,
                 distance_fn=settings.CHROMA_DISTANCE_FN)
    return _collection


def upsert(chunk_id: str, vector: list[float], metadata: dict, document: str) -> None:
    """Upsert a single chunk vector into the collection.

    Args:
        chunk_id: Unique identifier (matches SQLite chunk_id).
        vector: Embedding produced by ``encoder.encode(text, mode="passage")``.
        metadata: Dict of citation fields stored alongside the vector.
        document: Raw chunk text (never prefixed) — stored for retrieval.
    """
    _get_collection().upsert(
        ids=[chunk_id],
        embeddings=[vector],
        metadatas=[metadata],
        documents=[document],
    )


def query(vector: list[float], n_results: int) -> list[dict]:
    """Query the collection for the top-K nearest neighbours.

    Args:
        vector: Query embedding from ``encoder.encode(query, mode="query")``.
        n_results: Number of results to return. Capped at collection size so
            ChromaDB never receives a request larger than the available index.

    Returns:
        List of result dicts, each containing ``chunk_id``, ``distance``,
        ``document``, and all metadata fields stored at upsert time.
        Returns an empty list when the collection is empty.
    """
    col = _get_collection()
    available = col.count()
    if available == 0:
        return []
    actual_n = min(n_results, available)
    raw = col.query(
        query_embeddings=[vector],
        n_results=actual_n,
        include=["metadatas", "documents", "distances"],
    )
    results = []
    for i, chunk_id in enumerate(raw["ids"][0]):
        results.append({
            "chunk_id": chunk_id,
            "distance": float(raw["distances"][0][i]),
            "document": raw["documents"][0][i],
            **(raw["metadatas"][0][i] or {}),
        })
    return results


def count() -> int:
    """Return the number of vectors in the collection."""
    return _get_collection().count()
