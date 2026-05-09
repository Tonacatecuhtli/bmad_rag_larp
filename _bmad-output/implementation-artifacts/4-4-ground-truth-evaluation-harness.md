# Story 4.4: Ground-Truth Evaluation Harness

Status: done

## Story

As a **developer**,
I want `scripts/eval_retrieval.py` and `tests/ground_truth/ground_truth.jsonl` to provide a runnable evaluation harness that measures retrieval recall against known query/answer pairs,
so that I have an objective launch gate (recall@5 ≥ 0.80) that proves the system works on real lore questions before it is handed to librarians.

## Acceptance Criteria

**AC1 — JSONL format and recall@5 calculation:**
Given `tests/ground_truth/ground_truth.jsonl` is committed to the repository,
When `scripts/eval_retrieval.py` is run,
Then it checks whether each expected source file appears in the top-5 retrieved chunks for its question and reports recall@5 per query and overall.

**AC2 — Pass gate:**
Given the overall recall@5 score is ≥ 0.80,
When eval completes,
Then the harness exits with code 0 — launch gate passes.

**AC3 — Fail gate:**
Given the overall recall@5 score is < 0.80,
When eval completes,
Then the harness exits with code 1 and lists the failing queries — MVP is not declared complete until this passes.

**AC4 — Makefile integration:**
Given `make eval` is run,
When it completes,
Then it calls `scripts/eval_retrieval.py` and surfaces the pass/fail result clearly.

**AC5 — Example file:**
Given a developer opens `tests/ground_truth/` for the first time,
When they inspect the directory,
Then a companion `ground_truth.example.jsonl` file exists with 2–3 clearly labelled placeholder entries illustrating the exact format: `{"question": "Was ist die Definition von Magie ohne Einschränkung?", "expected_source_files": ["Inquisitionscodex_Band_III.pdf"]}`.

**AC6 — README authoring docs:**
The README documents the authoring process: who writes queries (librarians with domain knowledge), what makes a good adversarial entry (invented vocabulary, proper nouns, multi-hop questions), and how to run `make eval` to score retrieval quality.

## Tasks / Subtasks

- [x] Task 1: Create example and ground-truth JSONL files (AC1, AC5)
  - [x] 1.1 Create `tests/ground_truth/ground_truth.example.jsonl` — 2–3 labelled LARP-flavoured placeholder entries showing exact format
  - [x] 1.2 Create `tests/ground_truth/ground_truth.jsonl` — empty stub (librarians populate with real entries; empty file = vacuous recall@5 of 1.0, exit 0)
- [x] Task 2: Implement `scripts/eval_retrieval.py` (AC1–AC3)
  - [x] 2.1 Replace stub with `load_ground_truth(path)` — reads JSONL, returns list of dicts, exits 1 on parse error
  - [x] 2.2 Implement `evaluate(entries)` — calls `retrieve(question)` for each entry, checks top-5 filenames, returns `(recall_float, failures_list)`
  - [x] 2.3 Implement `main()` — loads file, calls evaluate, prints recall@5 and failing queries, exits 0/1
- [x] Task 3: Write tests (AC1–AC3)
  - [x] 3.1 Create `tests/test_eval_retrieval.py` — unit tests with mocked `retrieve()` covering: recall calculation, pass/fail exit codes, empty file, missing file, parse error
- [x] Task 4: Update README (AC4, AC6)
  - [x] 4.1 Add a "Ground-Truth Evaluation" subsection under `## Development` documenting authoring process, adversarial entry tips, and `make eval` usage

## Dev Notes

### Overview

Story 4.4 is a standalone evaluation script. It calls the real `retrieve()` function from `rag_nord/query/retriever.py` and measures recall@5: for each entry in the JSONL file, it checks whether at least one of the expected source filenames appears in the top-5 retrieved chunks.

The script lives in `scripts/` (thin CLI wrapper — no business logic). All logic is in importable functions so unit tests can import them directly without spawning subprocesses.

### Entry Point: `scripts/eval_retrieval.py`

**Replace the existing stub** (which raises `NotImplementedError`). The file already exists — do not create a new one.

Module structure (all logic must be importable from tests):

```python
#!/usr/bin/env python3
"""Ground-truth retrieval evaluation — launch gate: recall@5 >= 0.80 (FR39)."""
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


def load_ground_truth(path: Path) -> list[dict]:
    """Load and parse JSONL ground truth file. Exits 1 on missing file or parse error."""
    entries = []
    with path.open() as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                log.error("eval.parse_error", line=i, error=str(exc))
                print(f"ERROR: Invalid JSON on line {i}: {exc}", file=sys.stderr)
                sys.exit(1)
    return entries


def evaluate(entries: list[dict]) -> tuple[float, list[dict]]:
    """Run retrieval for each entry and compute recall@5.

    Returns (recall_float, failures) where failures is a list of
    {"question", "expected", "got"} dicts for any entry that missed.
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
        log.info("eval.query", question=question[:60], hit=hit,
                 top5=sorted(top5_filenames))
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

    entries = load_ground_truth(GROUND_TRUTH_PATH)

    if not entries:
        print("WARNING: ground_truth.jsonl is empty — nothing to evaluate.", file=sys.stderr)
        sys.exit(0)

    recall, failures = evaluate(entries)

    print(
        f"\nRecall@{TOP_K_EVAL}: {recall:.2%} "
        f"({int(recall * len(entries))}/{len(entries)} queries)",
        flush=True,
    )

    if failures:
        print(f"\nFailing queries ({len(failures)}):")
        for f in failures:
            print(f"  ✗ {f['question'][:80]}")
            print(f"    Expected: {f['expected']}")
            print(f"    Got:      {f['got']}")

    if recall >= RECALL_THRESHOLD:
        print(
            f"\n✅ PASS — recall@{TOP_K_EVAL} {recall:.2%} >= "
            f"{RECALL_THRESHOLD:.0%} launch gate",
            flush=True,
        )
        sys.exit(0)
    else:
        print(
            f"\n❌ FAIL — recall@{TOP_K_EVAL} {recall:.2%} < "
            f"{RECALL_THRESHOLD:.0%} launch gate",
            flush=True,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
```

### Recall@5 Logic

- **TOP_K_EVAL = 5**: Always check only the first 5 chunks regardless of `settings.RETRIEVAL_TOP_K`. The eval measures @5 specifically — if `RETRIEVAL_TOP_K` is 10, slice to `chunks[:5]`.
- **Hit condition**: `bool(expected_files & top5_filenames)` — at least one expected filename must appear in the top-5 returned chunk filenames. Exact match on `chunk["filename"]`.
- **Empty file**: Recall = 1.0 (vacuously all entries pass), exit 0. Log a warning.
- **retrieve() raises ValueError**: Do not catch — let it propagate; the script will exit with a traceback. Malformed queries in the eval file are a developer error.

### Encoder Prefix Scanner Guard

The `test_prefix_strings_only_in_encoder` test scans `scripts/` for the strings `"passage: "` and `"query: "` (with trailing space). The eval script must NOT contain these literal strings. The script calls `retrieve(question)` which handles prefixing internally — no raw prefix strings should appear in `eval_retrieval.py`.

### JSONL File Locations

| File | Role | Gitignored? |
|---|---|---|
| `tests/ground_truth/ground_truth.jsonl` | Actual eval data — populated by librarians | No — committed |
| `tests/ground_truth/ground_truth.example.jsonl` | Format reference — 2–3 placeholder entries | No — committed |

Both files must be committed. The directory `tests/ground_truth/` already exists.

### Example File Format (`ground_truth.example.jsonl`)

Each line is a JSON object. `expected_source_files` must match the `filename` field in chunk metadata exactly (as stored in SQLite / returned by `retrieve()`):

```jsonl
{"question": "Was ist die Definition von Magie ohne Einschränkung?", "expected_source_files": ["Inquisitionscodex_Band_III.pdf"]}
{"question": "Wie wird ein Zargnor-Ritual durchgeführt?", "expected_source_files": ["Zargnor_Kultbuch.pdf", "Ritualhandbuch_2024.pdf"]}
{"question": "Welche Strafen sieht der Kodex für unerlaubte Beschwörungen vor?", "expected_source_files": ["Inquisitionscodex_Band_III.pdf"]}
```

Good adversarial entries:
- Invented vocabulary unique to the LARP (words not in general German corpora)
- Proper nouns for characters, factions, or items
- Multi-hop questions that require combining information from multiple pages
- Procedural questions ("Wie wird...") that only make sense if the right source is retrieved

### `tests/test_eval_retrieval.py` Structure

Tests import `load_ground_truth` and `evaluate` directly from `scripts.eval_retrieval` (PYTHONPATH includes project root). Mock `retrieve` via `unittest.mock.patch`.

Key test cases:
- `test_perfect_recall` — all expected files in top-5 → recall=1.0
- `test_zero_recall` — no expected files in top-5 → recall=0.0
- `test_partial_recall_pass` — 4/4 hitting = 1.0 ≥ 0.80 → pass
- `test_partial_recall_fail` — 3/5 hitting = 0.6 < 0.80 → fail (check failures list populated)
- `test_empty_entries_returns_1_0` — empty list → recall 1.0, no failures
- `test_top5_slice` — retrieve returns 10 chunks, expected file is at position 6 → miss (not in top-5)
- `test_load_ground_truth_valid` — write temp JSONL file, load, verify count
- `test_load_ground_truth_invalid_json` — write bad JSON, verify SystemExit(1)

**How to mock retrieve:**
```python
from unittest.mock import patch, MagicMock
from rag_nord.query.retriever import RetrieveResult

def _make_chunks(filenames: list[str]) -> list[dict]:
    return [{"filename": f, "chunk_id": f"c{i}", "document": "", ...} for i, f in enumerate(filenames)]

mock_result = MagicMock(spec=RetrieveResult)
mock_result.chunks = _make_chunks(["Codex.pdf", "Other.pdf"])

with patch("scripts.eval_retrieval.retrieve", return_value=mock_result):
    recall, failures = evaluate([{"question": "test", "expected_source_files": ["Codex.pdf"]}])
assert recall == 1.0
```

**Import path for eval_retrieval:**
```python
# Since scripts/ is on PYTHONPATH (Makefile sets PYTHONPATH := $(CURDIR)):
from scripts.eval_retrieval import load_ground_truth, evaluate, RECALL_THRESHOLD, TOP_K_EVAL
```

Actually double check how PYTHONPATH is set in Makefile:
```
export PYTHONPATH := $(CURDIR)
```
So `scripts.eval_retrieval` is importable from tests.

### `make eval` — Already Wired

The Makefile already has:
```makefile
eval: ## Run ground-truth retrieval evaluation (launch gate: recall@5 >= 0.80)
	python scripts/eval_retrieval.py
```
Do not modify the Makefile — it already matches AC4.

### README Section to Add

Add under `## Development` (after the `make test` / `make eval` code block):

```markdown
### Ground-Truth Evaluation

`make eval` runs `scripts/eval_retrieval.py` against `tests/ground_truth/ground_truth.jsonl`.
The launch gate is **recall@5 ≥ 0.80** — exit code 0 means MVP is ready for librarians.

**Who writes the queries:** Librarians with corpus domain knowledge. Each entry is a question
a librarian would actually ask, paired with the filename(s) that should surface in the top-5 results.

**What makes a good adversarial entry:**
- Invented LARP vocabulary unique to your corpus (e.g. proper names, invented spells, faction names)
- Proper nouns for characters, locations, or artefacts
- Multi-hop questions that require the right source file to be retrievable
- Procedural questions ("Wie wird X durchgeführt?") tied to specific rulebook sections

**Format** — one JSON object per line in `tests/ground_truth/ground_truth.jsonl`:
```json
{"question": "Was ist die Definition von Magie ohne Einschränkung?", "expected_source_files": ["Inquisitionscodex_Band_III.pdf"]}
```
`expected_source_files` must exactly match the `filename` as stored in the metadata database.
See `tests/ground_truth/ground_truth.example.jsonl` for annotated placeholder entries.

**To add new entries:**
1. Identify a question where you know which source document(s) should appear in the top-5
2. Confirm the exact filename via: `sqlite3 data/metadata.db "SELECT DISTINCT filename FROM chunks"`
3. Add the entry to `ground_truth.jsonl` and run `make eval`
```

### Architecture Constraints (MUST NOT VIOLATE)

- `scripts/eval_retrieval.py` imports from `rag_nord.*` only — never from `ui/`
- Config accessed via `from config.settings import settings` if needed (actually the eval script doesn't need settings directly — `retrieve()` handles it internally)
- No `print()` in the `evaluate()` or `load_ground_truth()` functions (they are library-style) — `print()` only in `main()` for human-readable output; structured logging via structlog for machine-readable output
- No raw `"passage: "` or `"query: "` strings in the script (encoder prefix scanner)

### Testing Constraints

- Do NOT call `retrieve()` for real in unit tests — always mock it (requires live Chroma + encoder)
- The `ground_truth.example.jsonl` should use obviously fictional filenames (not real corpus filenames) so it passes as format documentation without claiming to be real eval data
- Full suite currently at 291 tests — new tests should bring it up; no regressions allowed

### Previous Story Intelligence (4.3)

- `retrieve(query_text)` signature: takes a single string, returns `RetrieveResult(chunks, fallback_used, no_match, query_truncated)`
- `chunk["filename"]` is the field to compare against `expected_source_files` (stored exactly as Drive filename with extension)
- `retrieve()` raises `ValueError` for empty/too-long queries — eval entries should be well-formed
- All script imports use `from rag_nord.logging_config import configure_structlog` for logging setup

### References

- Story 4.4 ACs — [Source: `_bmad-output/planning-artifacts/epics.md` lines 564–593]
- `scripts/` as thin CLI wrappers — [Source: `_bmad-output/planning-artifacts/architecture.md` §Structure Patterns]
- Ground truth dir — [Source: `_bmad-output/planning-artifacts/architecture.md` line 463–464]
- `make eval` target — [Source: `Makefile` line 15]
- FR39 ground-truth harness — [Source: `_bmad-output/planning-artifacts/architecture.md` line 427]
- PYTHONPATH = $(CURDIR) — [Source: `Makefile` line 6]
- Encoder prefix scanner — [Source: `tests/test_encoder.py::test_prefix_strings_only_in_encoder`]
- `retrieve()` signature — [Source: `rag_nord/query/retriever.py`]
- `RetrieveResult` dataclass — [Source: `rag_nord/query/retriever.py` lines 26–31]
- Existing eval stub — [Source: `scripts/eval_retrieval.py` (UPDATE, do not create new file)]

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6 (claude-sonnet-4.6) — bmad-dev-story

### Debug Log References

- `scripts/` imports `from rag_nord.logging_config import configure_structlog` — same pattern as embed_index.py and drive_sync.py.
- Test file imports `from scripts.eval_retrieval import ...` — works because Makefile sets `PYTHONPATH := $(CURDIR)` and pytest.ini picks it up.

### Completion Notes List

- Task 1: Created `tests/ground_truth/ground_truth.example.jsonl` (3 LARP-flavoured entries showing exact format) and `tests/ground_truth/ground_truth.jsonl` (empty — librarians populate with real corpus entries).
- Task 2: Replaced stub in `scripts/eval_retrieval.py` with full implementation: `load_ground_truth()`, `evaluate()` (recall@5, top-5 slice), `main()` with exit codes 0/1. All logic in importable functions.
- Task 3: Created `tests/test_eval_retrieval.py` — 15 tests covering: parse valid/invalid/empty JSONL, perfect/zero/partial recall, top-5 slice boundary, multiple expected files (any-match), missing file, empty file, pass/fail exit codes.
- Task 4: Added `### Ground-Truth Evaluation` subsection to README under `## Development`.
- Full suite: **306 tests passing** (15 new), 0 failures.

### File List

- `scripts/eval_retrieval.py` (modified — stub replaced with full implementation)
- `tests/ground_truth/ground_truth.example.jsonl` (created)
- `tests/ground_truth/ground_truth.jsonl` (created — empty stub)
- `tests/test_eval_retrieval.py` (created)
- `README.md` (modified — Ground-Truth Evaluation subsection added)

### Review Findings

- [x] [Review][Patch] Missing schema validation — `load_ground_truth()` does not check for required keys; entries with valid JSON but missing `"question"` or `"expected_source_files"` crash `evaluate()` with a raw `KeyError` traceback [scripts/eval_retrieval.py:76-78]
- [x] [Review][Patch] Float round-trip truncates displayed hit count — `int(recall * len(entries))` can yield wrong value for non-power-of-2 denominators; fix: use `len(entries) - len(failures)` [scripts/eval_retrieval.py:main()]
- [x] [Review][Patch] `print()` + `sys.exit()` inside `load_ground_truth()` violates spec constraint ("no print in library functions") — raise an exception instead; let `main()` print and exit [scripts/eval_retrieval.py:54-56]
- [x] [Review][Defer] Unhandled `retrieve()` exceptions crash evaluation mid-run — spec explicitly permits ValueError to propagate ("developer error"); other runtime exceptions also produce tracebacks; acceptable for a dev CLI tool — deferred, by spec design
- [x] [Review][Defer] `expected_source_files: []` silently counts as miss — `bool(set() & top5)` is always False; unlikely in dev-maintained file, no spec constraint — deferred, low-probability edge case

### Change Log

- 2026-05-09: Story 4.4 implemented — ground-truth eval harness with recall@5 launch gate; 15 new tests; README authoring guide added. 306 total tests passing.
- 2026-05-09: Code review complete — 3 patch, 2 defer, 2 dismiss.
