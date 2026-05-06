"""Tests for rag_nord/ingestion/lock.py — concurrency lock context manager."""
from __future__ import annotations

import fcntl
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

import rag_nord.ingestion.lock as lock_mod
from rag_nord.ingestion.lock import acquire_ingest_lock


# ── Helpers ───────────────────────────────────────────────────────────────────

def _patch_flock(side_effect=None):
    """Patch fcntl.flock in the lock module."""
    return patch.object(lock_mod.fcntl, "flock", side_effect=side_effect)


# ── Tests: happy path ─────────────────────────────────────────────────────────

def test_lock_acquired_successfully(tmp_path):
    """Lock context manager completes without error when flock succeeds."""
    with patch.object(lock_mod, "LOCK_FILE", tmp_path / ".ingest.lock"):
        with _patch_flock():
            with acquire_ingest_lock():
                pass  # no exception = success


def test_lock_file_created_in_data_dir(tmp_path):
    """Lock file is created inside the data/ directory."""
    lock_path = tmp_path / "data" / ".ingest.lock"
    with patch.object(lock_mod, "LOCK_FILE", lock_path):
        with _patch_flock():
            with acquire_ingest_lock():
                assert lock_path.exists()


def test_data_dir_created_if_missing(tmp_path):
    """data/ directory is created if it does not exist."""
    lock_path = tmp_path / "nonexistent" / ".ingest.lock"
    assert not lock_path.parent.exists()
    with patch.object(lock_mod, "LOCK_FILE", lock_path):
        with _patch_flock():
            with acquire_ingest_lock():
                assert lock_path.parent.exists()


def test_lock_acquire_uses_exclusive_nonblocking(tmp_path):
    """flock is called with LOCK_EX | LOCK_NB to acquire."""
    lock_path = tmp_path / ".ingest.lock"
    with patch.object(lock_mod, "LOCK_FILE", lock_path):
        with _patch_flock() as mock_flock:
            with acquire_ingest_lock():
                pass
    acquire_call = mock_flock.call_args_list[0]
    _, acquire_flags = acquire_call[0]
    assert acquire_flags == fcntl.LOCK_EX | fcntl.LOCK_NB


def test_lock_released_after_context_exits(tmp_path):
    """flock is called with LOCK_UN after the context block exits."""
    lock_path = tmp_path / ".ingest.lock"
    with patch.object(lock_mod, "LOCK_FILE", lock_path):
        with _patch_flock() as mock_flock:
            with acquire_ingest_lock():
                pass
    unlock_call = mock_flock.call_args_list[-1]
    _, release_flags = unlock_call[0]
    assert release_flags == fcntl.LOCK_UN


# ── Tests: lock collision ─────────────────────────────────────────────────────

def test_lock_collision_exits_with_code_1(tmp_path):
    """BlockingIOError from flock causes sys.exit(1)."""
    lock_path = tmp_path / ".ingest.lock"
    with patch.object(lock_mod, "LOCK_FILE", lock_path):
        with _patch_flock(side_effect=BlockingIOError):
            with pytest.raises(SystemExit) as exc_info:
                with acquire_ingest_lock():
                    pass
    assert exc_info.value.code == 1


def test_lock_collision_logs_actionable_error(tmp_path):
    """Lock collision logs an error with status='error' and actionable message."""
    lock_path = tmp_path / ".ingest.lock"
    with patch.object(lock_mod, "LOCK_FILE", lock_path):
        with _patch_flock(side_effect=BlockingIOError):
            with patch.object(lock_mod.log, "error") as mock_log_error:
                with pytest.raises(SystemExit):
                    with acquire_ingest_lock():
                        pass
    mock_log_error.assert_called_once()
    kwargs = mock_log_error.call_args[1]
    assert kwargs.get("status") == "error"
    assert "data/.ingest.lock" in kwargs.get("message", "")


# ── Tests: crash safety ───────────────────────────────────────────────────────

def test_lock_released_even_when_exception_raised_inside_context(tmp_path):
    """Lock is always released in finally block — even on crash inside context."""
    lock_path = tmp_path / ".ingest.lock"
    with patch.object(lock_mod, "LOCK_FILE", lock_path):
        with _patch_flock() as mock_flock:
            with pytest.raises(RuntimeError):
                with acquire_ingest_lock():
                    raise RuntimeError("simulated crash")
    # Last flock call must be LOCK_UN (release)
    unlock_call = mock_flock.call_args_list[-1]
    _, release_flags = unlock_call[0]
    assert release_flags == fcntl.LOCK_UN


def test_lock_not_released_when_collision_occurs(tmp_path):
    """LOCK_UN is NOT called when lock was never acquired (BlockingIOError)."""
    lock_path = tmp_path / ".ingest.lock"
    with patch.object(lock_mod, "LOCK_FILE", lock_path):
        with _patch_flock(side_effect=BlockingIOError) as mock_flock:
            with pytest.raises(SystemExit):
                with acquire_ingest_lock():
                    pass
    # Only one flock call (the failed acquire); no release call
    assert mock_flock.call_count == 1
