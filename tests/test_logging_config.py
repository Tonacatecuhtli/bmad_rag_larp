"""Tests for rag_nord/logging_config.py — structlog JSON configuration."""
from __future__ import annotations

import json

import structlog

import rag_nord.logging_config as lc_mod
from rag_nord.logging_config import configure_structlog


def setup_function():
    """Reset configured flag before each test."""
    lc_mod._configured = False
    structlog.reset_defaults()


def test_configure_structlog_marks_configured():
    """After configure_structlog(), _configured flag is True."""
    assert lc_mod._configured is False
    configure_structlog()
    assert lc_mod._configured is True


def test_configure_structlog_idempotent():
    """Calling configure_structlog() twice does not raise and stays configured."""
    configure_structlog()
    configure_structlog()
    assert lc_mod._configured is True


def test_log_event_renders_as_valid_json(capsys):
    """A log event after configure_structlog() outputs parseable JSON."""
    configure_structlog()
    log = structlog.get_logger()
    log.info("test.event", status="ok", filename="Doc.pdf")
    captured = capsys.readouterr()
    parsed = json.loads(captured.out.strip())
    assert parsed["event"] == "test.event"
    assert parsed["status"] == "ok"
    assert parsed["filename"] == "Doc.pdf"


def test_log_event_contains_level_field(capsys):
    """JSON output includes a 'level' field."""
    configure_structlog()
    log = structlog.get_logger()
    log.info("test.level")
    captured = capsys.readouterr()
    parsed = json.loads(captured.out.strip())
    assert "level" in parsed


def test_log_event_contains_timestamp_field(capsys):
    """JSON output includes a 'timestamp' field in ISO format."""
    configure_structlog()
    log = structlog.get_logger()
    log.info("test.timestamp")
    captured = capsys.readouterr()
    parsed = json.loads(captured.out.strip())
    assert "timestamp" in parsed
    # ISO timestamps contain a 'T' separator
    assert "T" in parsed["timestamp"]


def test_status_field_filterable(capsys):
    """status field is present in JSON so output can be filtered by grep."""
    configure_structlog()
    log = structlog.get_logger()
    log.info("convert.done", status="ocr_flagged", filename="scan.pdf")
    captured = capsys.readouterr()
    assert '"status": "ocr_flagged"' in captured.out


def test_second_call_is_no_op(capsys):
    """Second configure_structlog() call does not re-configure (no double output)."""
    configure_structlog()
    log = structlog.get_logger()
    log.info("first.event")
    out1 = capsys.readouterr().out

    configure_structlog()  # second call — should be no-op
    assert lc_mod._configured is True  # still configured, not reset
    log.info("second.event")
    out2 = capsys.readouterr().out
    # Both events should be valid JSON (no duplicate processor chains)
    json.loads(out1.strip())
    json.loads(out2.strip())
