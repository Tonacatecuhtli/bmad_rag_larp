"""Format priority and content deduplication — authoritative dedup logic.

All dedup decisions are made exclusively in this module. No other module may
replicate format priority or sha256 comparison logic.
"""
from collections import defaultdict
from pathlib import Path

import structlog

from rag_nord.metadata import store
from rag_nord.metadata.store import FileRecord

log = structlog.get_logger()


# ── Internal helpers ──────────────────────────────────────────────────────────

def _invert_str(s: str) -> tuple[int, ...]:
    """Return negated ordinals so that min() selects the lexicographically largest string."""
    return tuple(-ord(c) for c in s)


def _canonical(group: list[FileRecord]) -> FileRecord:
    """Select the canonical record from a group of logically-equivalent documents.

    Selection order:
      1. format_priority ASC  (1=Google Doc beats 3=PDF)
      2. modified_time DESC   (newer wins; ISO 8601 lexicographic comparison is correct)
      3. source_file_id DESC  (deterministic tiebreaker when both fields are equal)
    """
    return min(
        group,
        key=lambda r: (
            r.format_priority,
            _invert_str(r.modified_time),
            _invert_str(r.source_file_id),
        ),
    )


# ── Public API ────────────────────────────────────────────────────────────────

def dedup_files(files: list[FileRecord]) -> list[FileRecord]:
    """Apply format priority and modified_time deduplication across file records.

    Groups files by logical document name (filename stem, case-insensitive).
    Within each group the canonical record is selected; all others are marked
    suppressed in SQLite via store.suppress_file().

    Returns the list of canonical (non-suppressed) FileRecords.
    """
    if not files:
        return []

    # Group by logical document key: filename stem, lowercased
    groups: dict[str, list[FileRecord]] = defaultdict(list)
    for f in files:
        key = Path(f.filename).stem.lower()
        groups[key].append(f)

    canonical_records: list[FileRecord] = []
    for key, group in groups.items():
        winner = _canonical(group)
        canonical_records.append(winner)
        for loser in group:
            if loser.source_file_id != winner.source_file_id:
                store.suppress_file(loser.source_file_id)
                log.info(
                    "dedup.suppressed",
                    source_file_id=loser.source_file_id,
                    filename=loser.filename,
                    reason="lower_format_priority_or_older",
                    canonical_id=winner.source_file_id,
                )

    log.info(
        "dedup.complete",
        total_input=len(files),
        canonical=len(canonical_records),
        suppressed=len(files) - len(canonical_records),
    )
    return canonical_records


def is_content_unchanged(source_file_id: str, content_hash: str) -> bool:
    """Return True if this file already has indexed chunks with a matching content_hash.

    Called by the extractor (Story 2.3) after computing the document hash to decide
    whether re-chunking and re-embedding are needed. If True, extraction can be skipped.
    """
    return store.chunk_exists_with_hash(source_file_id, content_hash)
