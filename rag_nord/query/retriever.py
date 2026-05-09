"""Retriever — semantic search with per-word substring fallback.

Primary path: encode query → Chroma cosine search (FR16).
Fallback path: per-word substring search in SQLite when semantic returns
nothing (FR17 — invented vocabulary / proper nouns with no embedding anchor).
No-match: explicit signal when both paths fail (FR20).
Query validation (empty, length) enforced before any embedding (FR22).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import structlog

from config.settings import settings
from rag_nord.embeddings import encoder
from rag_nord.index import chroma
from rag_nord.metadata import store

log = structlog.get_logger()


@dataclass
class RetrieveResult:
    chunks: list[dict] = field(default_factory=list)
    fallback_used: bool = False
    no_match: bool = False
    query_truncated: bool = False


def retrieve(query_text: str) -> RetrieveResult:
    """Retrieve top-K chunks for a query string.

    Semantic search via Chroma (primary). Per-word substring search via SQLite
    (fallback when semantic returns nothing). Explicit no-match when both fail.

    ``fallback_used`` is set to ``True`` whenever the fallback path is
    triggered — even when it finds nothing — so callers can distinguish
    "no fallback needed" from "fallback tried, nothing found".

    Args:
        query_text: Raw German query text. Must not be prefixed — ``encoder`` handles that.

    Returns:
        RetrieveResult with chunks list, fallback_used flag, and no_match flag.

    Raises:
        ValueError: If query_text is empty/whitespace or exceeds ``settings.QUERY_MAX_LEN`` (FR22).
    """
    if not query_text.strip():
        raise ValueError("Query must not be empty.")
    if len(query_text) > settings.QUERY_MAX_LEN:
        raise ValueError(
            f"Query length {len(query_text)} exceeds limit {settings.QUERY_MAX_LEN}. "
            "Shorten your query and try again."
        )

    log.info("retriever.query", query_len=len(query_text))

    token_count = encoder.count_tokens(query_text, mode="query")
    query_truncated = token_count > settings.EMBEDDING_MAX_TOKENS
    if query_truncated:
        log.warning(
            "retriever.query_truncated",
            token_count=token_count,
            max_tokens=settings.EMBEDDING_MAX_TOKENS,
        )

    vector = encoder.encode(query_text, mode="query")
    semantic_results = chroma.query(vector, n_results=settings.RETRIEVAL_TOP_K)

    if semantic_results:
        # Filter out chunks whose distance exceeds the relevance threshold.
        # Chroma always returns exactly n_results regardless of quality, so without
        # this filter a query about absent topics still receives K irrelevant chunks,
        # causing the LLM to return "not found" with spurious citations attached.
        filtered = [
            r for r in semantic_results
            if r["distance"] <= settings.RETRIEVAL_DISTANCE_THRESHOLD
        ]
        if filtered:
            # Normalise web_view_link to "" for type consistency with fallback path.
            for r in filtered:
                r["web_view_link"] = r.get("web_view_link") or ""
            log.info("retriever.semantic_hit", count=len(filtered))
            return RetrieveResult(chunks=filtered, query_truncated=query_truncated)
        log.info(
            "retriever.distance_threshold_exceeded",
            threshold=settings.RETRIEVAL_DISTANCE_THRESHOLD,
            best_distance=min(r["distance"] for r in semantic_results),
        )

    log.info("retriever.fallback_triggered")

    # FR17: split into words and search per-word so invented proper nouns
    # (e.g. "Zargnor") can be found even when the full sentence has no
    # verbatim chunk match.
    words = [w for w in query_text.split() if len(w) > 2]
    seen_ids: set[str] = set()
    fallback_records: list = []
    for word in words:
        for record in store.search_chunks_by_text(word, limit=settings.RETRIEVAL_TOP_K):
            if record.chunk_id not in seen_ids:
                seen_ids.add(record.chunk_id)
                fallback_records.append(record)
        if len(fallback_records) >= settings.RETRIEVAL_TOP_K:
            break
    fallback_records = fallback_records[:settings.RETRIEVAL_TOP_K]

    if fallback_records:
        log.info("retriever.fallback_hit", count=len(fallback_records))
        chunks = [
            {
                "chunk_id": c.chunk_id,
                "distance": None,
                "document": c.chunk_text,
                "source_file_id": c.source_file_id,
                "filename": c.filename,
                "page_number": c.page_number if c.page_number is not None else -1,
                "chunk_index": c.chunk_index,
                "web_view_link": c.web_view_link or "",
            }
            for c in fallback_records
        ]
        return RetrieveResult(chunks=chunks, fallback_used=True, query_truncated=query_truncated)

    log.info("retriever.no_match")
    return RetrieveResult(no_match=True, fallback_used=True, query_truncated=query_truncated)

