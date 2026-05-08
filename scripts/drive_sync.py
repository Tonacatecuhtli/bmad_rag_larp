#!/usr/bin/env python3
"""Drive sync CLI — thin wrapper around rag_nord/ingestion/drive.py.

All business logic lives in drive.py. This script only wires together
build_service() + sync_drive() and applies the ingest lock.
"""
import structlog

from rag_nord.ingestion.drive import build_service, sync_drive
from rag_nord.ingestion.lock import acquire_ingest_lock
from rag_nord.logging_config import configure_structlog

log = structlog.get_logger()


def main() -> None:
    configure_structlog()
    with acquire_ingest_lock():
        service = build_service()
        sync_drive(service)


if __name__ == "__main__":
    main()

