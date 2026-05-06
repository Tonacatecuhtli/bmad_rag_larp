"""Tests for scripts/drive_sync.py — lock wiring and structlog configuration."""
from __future__ import annotations

from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import scripts.drive_sync as script_mod


def _null_lock():
    """Return a no-op context manager to replace acquire_ingest_lock."""
    return nullcontext()


def test_drive_sync_acquires_lock():
    """drive_sync.main() calls acquire_ingest_lock()."""
    with (
        patch("scripts.drive_sync.acquire_ingest_lock") as mock_lock,
        patch("scripts.drive_sync.configure_structlog"),
        patch("scripts.drive_sync.build_service", return_value=MagicMock()),
        patch("scripts.drive_sync.sync_drive", return_value=[]),
    ):
        mock_lock.return_value = nullcontext()
        script_mod.main()
    mock_lock.assert_called_once()


def test_drive_sync_configures_structlog():
    """drive_sync.main() calls configure_structlog()."""
    with (
        patch("scripts.drive_sync.acquire_ingest_lock", return_value=nullcontext()),
        patch("scripts.drive_sync.configure_structlog") as mock_configure,
        patch("scripts.drive_sync.build_service", return_value=MagicMock()),
        patch("scripts.drive_sync.sync_drive", return_value=[]),
    ):
        script_mod.main()
    mock_configure.assert_called_once()


def test_drive_sync_configures_structlog_before_lock():
    """configure_structlog is called before acquire_ingest_lock."""
    call_order = []

    def track_configure():
        call_order.append("configure")

    def track_lock():
        call_order.append("lock")
        return nullcontext()

    with (
        patch("scripts.drive_sync.configure_structlog", side_effect=track_configure),
        patch("scripts.drive_sync.acquire_ingest_lock", side_effect=track_lock),
        patch("scripts.drive_sync.build_service", return_value=MagicMock()),
        patch("scripts.drive_sync.sync_drive", return_value=[]),
    ):
        script_mod.main()

    assert call_order == ["configure", "lock"]
