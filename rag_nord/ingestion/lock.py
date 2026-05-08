"""Concurrency lock — prevents simultaneous ingest runs.

Usage in ingest scripts:
    from rag_nord.ingestion.lock import acquire_ingest_lock

    with acquire_ingest_lock():
        ...  # ingest work here
"""
from __future__ import annotations

import contextlib
import fcntl
import sys
from pathlib import Path

import structlog

LOCK_FILE = Path("data/.ingest.lock")
log = structlog.get_logger()


@contextlib.contextmanager
def acquire_ingest_lock():
    """Acquire an exclusive non-blocking file lock for the duration of the context.

    Exits with code 1 if the lock is already held by another process.
    Always releases the lock in a finally block — safe against crashes.
    """
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = LOCK_FILE.open("w")
    except OSError as exc:
        log.error(
            "ingest.lock_open_failed",
            status="error",
            message=f"Cannot open lock file {LOCK_FILE}: {exc}",
        )
        sys.exit(1)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fd.close()
        log.error(
            "ingest.lock_collision",
            status="error",
            message="Ingest already in progress — remove data/.ingest.lock if the previous run has finished",
        )
        sys.exit(1)
    try:
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            fd.close()
