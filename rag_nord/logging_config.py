"""Structlog JSON configuration — call once at process startup.

Usage in ingest scripts:
    from rag_nord.logging_config import configure_structlog

    def main() -> None:
        configure_structlog()
        ...
"""
from __future__ import annotations

import logging
import threading

import structlog

_configured = False
_lock = threading.Lock()


def configure_structlog(log_level: int = logging.INFO) -> None:
    """Configure structlog for JSON output. Idempotent and thread-safe."""
    global _configured
    with _lock:
        if _configured:
            return
        structlog.configure(
            processors=[
                structlog.stdlib.add_log_level,
                structlog.processors.TimeStamper(fmt="iso"),
                structlog.processors.JSONRenderer(),
            ],
            wrapper_class=structlog.make_filtering_bound_logger(log_level),
            context_class=dict,
            logger_factory=structlog.PrintLoggerFactory(),
        )
        _configured = True
