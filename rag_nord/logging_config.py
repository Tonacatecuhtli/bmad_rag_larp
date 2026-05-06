"""Structlog JSON configuration — call once at process startup.

Usage in ingest scripts:
    from rag_nord.logging_config import configure_structlog

    def main() -> None:
        configure_structlog()
        ...
"""
from __future__ import annotations

import structlog

_configured = False


def configure_structlog() -> None:
    """Configure structlog for JSON output. Idempotent — safe to call multiple times."""
    global _configured
    if _configured:
        return
    structlog.configure(
        processors=[
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(0),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
    )
    _configured = True
