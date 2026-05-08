"""Semantic text chunker — splits ExtractionResult into ChunkRecords.

Produces raw text chunks only; never adds the e5 passage/query prefix.
Prefix injection is the sole responsibility of rag_nord/embeddings/encoder.py.
Never touches SQLite — callers call store.upsert_chunk() with the results.

Note: each chunk's ``content_hash`` stores the SHA-256 of the full source
document text (from ExtractionResult.content_hash), NOT a per-chunk hash.
This allows ``dedup.is_content_unchanged()`` to detect re-ingestion of
unchanged documents by querying ``chunk_exists_with_hash()``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from rag_nord.ingestion.extractor import ExtractionResult
from rag_nord.metadata.store import ChunkRecord, FileRecord

# ── Constants ──────────────────────────────────────────────────────────────────

CHUNK_TOKENS = 400
OVERLAP_TOKENS = 50
assert OVERLAP_TOKENS < CHUNK_TOKENS, (
    f"OVERLAP_TOKENS ({OVERLAP_TOKENS}) must be < CHUNK_TOKENS ({CHUNK_TOKENS}) "
    "or the chunker will loop forever"
)


# ── Tokenizer ─────────────────────────────────────────────────────────────────

def _tokenize(text: str) -> list[str]:
    """Whitespace-split tokenizer. 1 word ≈ 1 BERT token for German text."""
    return text.split()


# ── Public API ─────────────────────────────────────────────────────────────────

def chunk_document(
    result: ExtractionResult, record: FileRecord
) -> list[ChunkRecord]:
    """Split an ExtractionResult into ChunkRecords with 400-token/50-overlap windows.

    Args:
        result: Extracted text with page-level boundaries.
        record: Source file metadata; provides web_view_link for citations.

    Returns:
        Ordered list of ChunkRecords (may be empty for blank documents).
    """
    # Build flat word list preserving page provenance
    words: list[str] = []
    word_pages: list[Optional[int]] = []
    for page in result.pages:
        page_words = _tokenize(page.text)
        words.extend(page_words)
        word_pages.extend([page.page_number] * len(page_words))

    if not words:
        return []

    chunks: list[ChunkRecord] = []
    idx = 0
    chunk_index = 0
    step = CHUNK_TOKENS - OVERLAP_TOKENS

    while idx < len(words):
        window = words[idx: idx + CHUNK_TOKENS]
        text = " ".join(window)
        page_num = word_pages[idx]

        chunks.append(ChunkRecord(
            chunk_id=f"{result.source_file_id}_{chunk_index:04d}",
            source_file_id=result.source_file_id,
            filename=result.filename,
            web_view_link=record.web_view_link,
            page_number=page_num,
            chunk_index=chunk_index,
            token_count=len(window),
            content_hash=result.content_hash,
            ingest_timestamp=datetime.now(timezone.utc).isoformat(),
            chunk_text=text,
        ))
        idx += step
        chunk_index += 1

    return chunks
