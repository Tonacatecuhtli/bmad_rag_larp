#!/usr/bin/env python3
"""Ground-truth retrieval evaluation — launch gate: recall@5 >= 0.80 (FR39).

Usage:
    python scripts/eval_retrieval.py
    make eval

Reads tests/ground_truth/ground_truth.jsonl and checks whether each expected
source file appears in the top-5 retrieved chunks for its question.

Exit codes:
    0 — recall@5 >= 0.80 (launch gate passes) or file is empty
    1 — recall@5 < 0.80, or file is missing, or parse error
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import structlog

from rag_nord.logging_config import configure_structlog
from rag_nord.query.retriever import retrieve

log = structlog.get_logger()

GROUND_TRUTH_PATH = Path("tests/ground_truth/ground_truth.jsonl")
RECALL_THRESHOLD = 0.80
TOP_K_EVAL = 5  # always evaluate at exactly top-5 regardless of RETRIEVAL_TOP_K setting
_REQUIRED_KEYS = frozenset({"question", "expected_source_files"})


def load_ground_truth(path: Path) -> list[dict]:
    """Load and parse a JSONL ground-truth file.

    Args:
        path: Path to the JSONL file.

    Returns:
        List of dicts, each with "question" and "expected_source_files" keys.

    Raises:
        ValueError: On JSON parse error or missing required keys.
    """
    entries = []
    with path.open() as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                log.error("eval.parse_error", line=i, error=str(exc))
                raise ValueError(f"Invalid JSON on line {i}: {exc}") from exc
            missing = _REQUIRED_KEYS - entry.keys()
            if missing:
                log.error("eval.schema_error", line=i, missing=sorted(missing))
                raise ValueError(
                    f"Entry on line {i} is missing required keys: {sorted(missing)}"
                )
            entries.append(entry)
    return entries


def evaluate(entries: list[dict]) -> tuple[float, list[dict]]:
    """Run retrieval for each entry and compute recall@5.

    For each entry, calls retrieve(question) and checks whether at least one
    expected_source_file appears in the filenames of the top-5 returned chunks.

    Args:
        entries: List of ground-truth dicts with "question" and
                 "expected_source_files" keys.

    Returns:
        Tuple of (recall_float, failures) where failures is a list of
        {"question", "expected", "got"} dicts for entries that missed.
    """
    hits = 0
    failures = []
    for entry in entries:
        question = entry["question"]
        expected_files = set(entry["expected_source_files"])
        result = retrieve(question)
        top5_filenames = {chunk["filename"] for chunk in result.chunks[:TOP_K_EVAL]}
        hit = bool(expected_files & top5_filenames)
        if hit:
            hits += 1
        else:
            failures.append({
                "question": question,
                "expected": sorted(expected_files),
                "got": sorted(top5_filenames),
            })
        log.info(
            "eval.query",
            question=question[:60],
            hit=hit,
            top5=sorted(top5_filenames),
        )
    recall = hits / len(entries) if entries else 1.0
    return recall, failures


def main() -> None:
    configure_structlog()

    if not GROUND_TRUTH_PATH.exists():
        print(f"ERROR: Ground truth file not found: {GROUND_TRUTH_PATH}", file=sys.stderr)
        print(
            "Create it with at least one entry, "
            "or copy from tests/ground_truth/ground_truth.example.jsonl",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        entries = load_ground_truth(GROUND_TRUTH_PATH)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)

    if not entries:
        print("WARNING: ground_truth.jsonl is empty — nothing to evaluate.", file=sys.stderr)
        sys.exit(0)

    recall, failures = evaluate(entries)

    hits = len(entries) - len(failures)
    print(
        f"\nRecall@{TOP_K_EVAL}: {recall:.2%} "
        f"({hits}/{len(entries)} queries)",
        flush=True,
    )

    if failures:
        print(f"\nFailing queries ({len(failures)}):")
        for f in failures:
            print(f"  \u2717 {f['question'][:80]}")
            print(f"    Expected: {f['expected']}")
            print(f"    Got:      {f['got']}")

    if recall >= RECALL_THRESHOLD:
        print(
            f"\n\u2705 PASS \u2014 recall@{TOP_K_EVAL} {recall:.2%} >= "
            f"{RECALL_THRESHOLD:.0%} launch gate",
            flush=True,
        )
        sys.exit(0)
    else:
        print(
            f"\n\u274c FAIL \u2014 recall@{TOP_K_EVAL} {recall:.2%} < "
            f"{RECALL_THRESHOLD:.0%} launch gate",
            flush=True,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()

