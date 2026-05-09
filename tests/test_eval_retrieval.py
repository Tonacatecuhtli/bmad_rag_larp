"""Tests for scripts/eval_retrieval.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from rag_nord.query.retriever import RetrieveResult
from scripts.eval_retrieval import (
    RECALL_THRESHOLD,
    TOP_K_EVAL,
    evaluate,
    load_ground_truth,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_result(filenames: list[str]) -> RetrieveResult:
    chunks = [
        {
            "chunk_id": f"c{i}",
            "filename": fn,
            "document": "text",
            "distance": 0.1,
            "source_file_id": f"id{i}",
            "page_number": 1,
            "chunk_index": i,
            "web_view_link": "",
        }
        for i, fn in enumerate(filenames)
    ]
    return RetrieveResult(chunks=chunks)


def _make_entries(*pairs: tuple[str, list[str]]) -> list[dict]:
    return [{"question": q, "expected_source_files": ef} for q, ef in pairs]


# ── load_ground_truth tests ───────────────────────────────────────────────────

def test_load_ground_truth_valid(tmp_path):
    """Parses valid JSONL and returns all entries."""
    f = tmp_path / "gt.jsonl"
    f.write_text(
        '{"question": "Was ist Magie?", "expected_source_files": ["Codex.pdf"]}\n'
        '{"question": "Wer ist Gawan?", "expected_source_files": ["Artus.pdf"]}\n'
    )
    entries = load_ground_truth(f)
    assert len(entries) == 2
    assert entries[0]["question"] == "Was ist Magie?"
    assert entries[1]["expected_source_files"] == ["Artus.pdf"]


def test_load_ground_truth_skips_blank_lines(tmp_path):
    """Blank lines are skipped without error."""
    f = tmp_path / "gt.jsonl"
    f.write_text(
        '{"question": "Q1", "expected_source_files": ["A.pdf"]}\n'
        "\n"
        '{"question": "Q2", "expected_source_files": ["B.pdf"]}\n'
    )
    entries = load_ground_truth(f)
    assert len(entries) == 2


def test_load_ground_truth_invalid_json_exits(tmp_path):
    """Invalid JSON on any line raises ValueError."""
    f = tmp_path / "gt.jsonl"
    f.write_text('{"question": "ok", "expected_source_files": ["X.pdf"]}\nnot json\n')
    with pytest.raises(ValueError, match="Invalid JSON on line 2"):
        load_ground_truth(f)


def test_load_ground_truth_missing_required_keys(tmp_path):
    """Entry missing required keys raises ValueError."""
    f = tmp_path / "gt.jsonl"
    f.write_text('{"question": "Was ist Magie?"}\n')  # missing expected_source_files
    with pytest.raises(ValueError, match="missing required keys"):
        load_ground_truth(f)


def test_load_ground_truth_empty_file(tmp_path):
    """Empty file returns empty list without error."""
    f = tmp_path / "gt.jsonl"
    f.write_text("")
    entries = load_ground_truth(f)
    assert entries == []


# ── evaluate() tests ──────────────────────────────────────────────────────────

def test_evaluate_perfect_recall():
    """All expected files in top-5 → recall 1.0, no failures."""
    entries = _make_entries(
        ("Was ist Magie?", ["Codex.pdf"]),
        ("Wer ist Gawan?", ["Artus.pdf"]),
    )
    with patch(
        "scripts.eval_retrieval.retrieve",
        side_effect=[
            _make_result(["Codex.pdf", "Other.pdf"]),
            _make_result(["Artus.pdf"]),
        ],
    ):
        recall, failures = evaluate(entries)
    assert recall == 1.0
    assert failures == []


def test_evaluate_zero_recall():
    """No expected files in top-5 → recall 0.0, all entries in failures."""
    entries = _make_entries(
        ("Was ist Magie?", ["Missing.pdf"]),
        ("Wer ist Gawan?", ["AlsoMissing.pdf"]),
    )
    with patch(
        "scripts.eval_retrieval.retrieve",
        side_effect=[
            _make_result(["Wrong1.pdf", "Wrong2.pdf"]),
            _make_result(["Wrong3.pdf"]),
        ],
    ):
        recall, failures = evaluate(entries)
    assert recall == 0.0
    assert len(failures) == 2


def test_evaluate_partial_recall_pass():
    """4/5 hits = 0.80 → at threshold, passes."""
    entries = _make_entries(
        ("Q1", ["A.pdf"]),
        ("Q2", ["B.pdf"]),
        ("Q3", ["C.pdf"]),
        ("Q4", ["D.pdf"]),
        ("Q5", ["Missing.pdf"]),
    )
    side_effects = [
        _make_result(["A.pdf"]),
        _make_result(["B.pdf"]),
        _make_result(["C.pdf"]),
        _make_result(["D.pdf"]),
        _make_result(["Wrong.pdf"]),
    ]
    with patch("scripts.eval_retrieval.retrieve", side_effect=side_effects):
        recall, failures = evaluate(entries)
    assert recall == pytest.approx(0.80)
    assert len(failures) == 1
    assert failures[0]["question"] == "Q5"


def test_evaluate_partial_recall_fail():
    """3/5 hits = 0.60 < 0.80 → below threshold, has failures."""
    entries = _make_entries(
        ("Q1", ["A.pdf"]),
        ("Q2", ["B.pdf"]),
        ("Q3", ["C.pdf"]),
        ("Q4", ["Missing.pdf"]),
        ("Q5", ["AlsoMissing.pdf"]),
    )
    side_effects = [
        _make_result(["A.pdf"]),
        _make_result(["B.pdf"]),
        _make_result(["C.pdf"]),
        _make_result(["Wrong.pdf"]),
        _make_result(["Wrong.pdf"]),
    ]
    with patch("scripts.eval_retrieval.retrieve", side_effect=side_effects):
        recall, failures = evaluate(entries)
    assert recall == pytest.approx(0.60)
    assert len(failures) == 2
    assert recall < RECALL_THRESHOLD


def test_evaluate_empty_entries_returns_perfect_recall():
    """Empty list → recall 1.0 (vacuously true), no failures."""
    recall, failures = evaluate([])
    assert recall == 1.0
    assert failures == []


def test_evaluate_top5_slice_only():
    """Expected file at position 6 (index 5) does NOT count as a hit (recall@5 only)."""
    entries = _make_entries(("Q1", ["Sixth.pdf"]))
    # Sixth.pdf is at index 5 — beyond top-5
    filenames = ["F1.pdf", "F2.pdf", "F3.pdf", "F4.pdf", "F5.pdf", "Sixth.pdf"]
    with patch("scripts.eval_retrieval.retrieve", return_value=_make_result(filenames)):
        recall, failures = evaluate(entries)
    assert recall == 0.0
    assert len(failures) == 1
    # Confirm only top-5 filenames are in "got"
    assert "Sixth.pdf" not in failures[0]["got"]


def test_evaluate_multiple_expected_files_any_match():
    """Hit if ANY expected file appears in top-5 (not all required)."""
    entries = _make_entries(("Q1", ["Rare.pdf", "Common.pdf"]))
    with patch(
        "scripts.eval_retrieval.retrieve",
        return_value=_make_result(["Common.pdf", "Other.pdf"]),
    ):
        recall, failures = evaluate(entries)
    assert recall == 1.0
    assert failures == []


# ── main() integration tests ──────────────────────────────────────────────────

def test_main_missing_file_exits_1(tmp_path, monkeypatch):
    """Missing ground_truth.jsonl → exit code 1."""
    import scripts.eval_retrieval as ev
    monkeypatch.setattr(ev, "GROUND_TRUTH_PATH", tmp_path / "nonexistent.jsonl")
    with pytest.raises(SystemExit) as exc:
        ev.main()
    assert exc.value.code == 1


def test_main_empty_file_exits_0(tmp_path, monkeypatch):
    """Empty ground_truth.jsonl → exit code 0 (nothing to evaluate)."""
    import scripts.eval_retrieval as ev
    gt = tmp_path / "gt.jsonl"
    gt.write_text("")
    monkeypatch.setattr(ev, "GROUND_TRUTH_PATH", gt)
    monkeypatch.setattr(ev, "configure_structlog", lambda: None)
    with pytest.raises(SystemExit) as exc:
        ev.main()
    assert exc.value.code == 0


def test_main_pass_exits_0(tmp_path, monkeypatch):
    """recall@5 >= 0.80 → exit code 0."""
    import scripts.eval_retrieval as ev
    gt = tmp_path / "gt.jsonl"
    gt.write_text('{"question": "Was?", "expected_source_files": ["Found.pdf"]}\n')
    monkeypatch.setattr(ev, "GROUND_TRUTH_PATH", gt)
    monkeypatch.setattr(ev, "configure_structlog", lambda: None)
    with patch("scripts.eval_retrieval.retrieve", return_value=_make_result(["Found.pdf"])):
        with pytest.raises(SystemExit) as exc:
            ev.main()
    assert exc.value.code == 0


def test_main_fail_exits_1(tmp_path, monkeypatch):
    """recall@5 < 0.80 → exit code 1."""
    import scripts.eval_retrieval as ev
    gt = tmp_path / "gt.jsonl"
    gt.write_text('{"question": "Was?", "expected_source_files": ["Missing.pdf"]}\n')
    monkeypatch.setattr(ev, "GROUND_TRUTH_PATH", gt)
    monkeypatch.setattr(ev, "configure_structlog", lambda: None)
    with patch("scripts.eval_retrieval.retrieve", return_value=_make_result(["Wrong.pdf"])):
        with pytest.raises(SystemExit) as exc:
            ev.main()
    assert exc.value.code == 1
