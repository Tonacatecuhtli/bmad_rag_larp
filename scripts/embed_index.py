#!/usr/bin/env python3
"""Embedding and Chroma index build entry point — implemented in Story 3.2."""
from rag_nord.ingestion.lock import acquire_ingest_lock
from rag_nord.logging_config import configure_structlog


def main() -> None:
    configure_structlog()
    with acquire_ingest_lock():
        raise NotImplementedError("Story 3.2: Chroma Vector Index & Embedding Script")


if __name__ == "__main__":
    main()
