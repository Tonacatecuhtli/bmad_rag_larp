#!/usr/bin/env python3
"""Drive sync CLI — thin wrapper around rag_nord/ingestion/drive.py.

All business logic lives in drive.py. This script only wires together
build_service() + sync_drive() and prints the summary.
"""
import collections

import structlog

from rag_nord.ingestion.drive import build_service, sync_drive

log = structlog.get_logger()


def main() -> None:
    service = build_service()
    records = sync_drive(service)
    mime_counts = collections.Counter(r.mime_type for r in records)
    log.info(
        "drive_sync.summary",
        total=len(records),
        google_docs=mime_counts.get("application/vnd.google-apps.document", 0),
        docx=mime_counts.get(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document", 0
        ),
        pdf=mime_counts.get("application/pdf", 0),
    )


if __name__ == "__main__":
    main()

