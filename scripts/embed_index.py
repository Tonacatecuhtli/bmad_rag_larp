#!/usr/bin/env python3
"""Embedding and Chroma index build entry point.

Pipeline: store.get_all_chunks → encoder.encode(passage) → chroma.upsert
No business logic lives here; all logic is in rag_nord.* modules.
"""
import structlog

from rag_nord.embeddings import encoder
from rag_nord.index import chroma
from rag_nord.ingestion.lock import acquire_ingest_lock
from rag_nord.logging_config import configure_structlog
from rag_nord.metadata import store

log = structlog.get_logger()


def run() -> None:
    chunks = store.get_all_chunks()
    log.info("embed.start", chunk_count=len(chunks))

    for chunk in chunks:
        vector = encoder.encode(chunk.chunk_text, mode="passage")
        chroma.upsert(
            chunk_id=chunk.chunk_id,
            vector=vector,
            metadata={
                "source_file_id": chunk.source_file_id,
                "filename": chunk.filename,
                "page_number": chunk.page_number if chunk.page_number is not None else -1,
                "chunk_index": chunk.chunk_index,
                "web_view_link": chunk.web_view_link or "",
            },
            document=chunk.chunk_text,
        )
        log.info("embed.chunk", chunk_id=chunk.chunk_id, filename=chunk.filename)

    log.info("embed.done", chunk_count=len(chunks))


def main() -> None:
    configure_structlog()
    store.init_db()
    with acquire_ingest_lock():
        run()


if __name__ == "__main__":
    main()
