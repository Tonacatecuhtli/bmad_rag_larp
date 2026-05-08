#!/usr/bin/env python3
"""Convert extracted documents to chunks and store in SQLite — pipeline entry point.

Pipeline: build_service → get_active_files → extract → dedup-check → chunk → upsert
No business logic lives here; all logic is in rag_nord.* modules.
"""
import structlog

from rag_nord.ingestion import chunker, dedup, extractor
from rag_nord.ingestion.drive import build_service
from rag_nord.ingestion.lock import acquire_ingest_lock
from rag_nord.logging_config import configure_structlog
from rag_nord.metadata import store

log = structlog.get_logger()


def run() -> None:
    configure_structlog()
    with acquire_ingest_lock():
        service = build_service()
        active_files = store.get_active_files()
        active_files = dedup.dedup_files(active_files)
        log.info("convert.start", file_count=len(active_files))

        for record in active_files:
            try:
                result = extractor.extract_file(record, service)
                if result is None:
                    continue  # extractor already logged status="skipped"

                if dedup.is_content_unchanged(record.source_file_id, result.content_hash):
                    log.info("convert.skipped", filename=record.filename,
                             reason="content unchanged")
                    continue

                chunks = chunker.chunk_document(result, record)
                for chunk in chunks:
                    store.upsert_chunk(chunk)

                log.info("convert.done", filename=record.filename,
                         chunk_count=len(chunks))
            except Exception as exc:
                log.error("convert.error", filename=record.filename,
                          error=str(exc), status="error")


if __name__ == "__main__":
    run()
