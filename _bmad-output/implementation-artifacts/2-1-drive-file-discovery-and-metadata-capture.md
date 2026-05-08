# Story 2.1: Drive File Discovery & Metadata Capture

Status: done

<!-- Note: Validation is optional. Run validate-create-story for quality check before dev-story. -->

## Story

As a **developer**,
I want `scripts/drive_sync.py` to recursively traverse the configured Drive folder tree, capture metadata for all supported files, and persist file records to SQLite,
so that I have a complete, structured inventory of the corpus before any text extraction begins.

## Acceptance Criteria

1. **Given** a configured `DRIVE_FOLDER_ID` and valid OAuth credentials,
   **when** I run `python scripts/drive_sync.py`,
   **then** all files in the folder tree (including nested subfolders) are discovered and their metadata recorded in SQLite: `source_file_id`, `filename`, `mime_type`, `modified_time`, `folder_path`, `web_view_link`.

2. **Given** the Drive folder contains any file,
   **when** sync runs,
   **then** only files matching the supported mime types (Google Docs: `application/vnd.google-apps.document`, DOCX: `application/vnd.openxmlformats-officedocument.wordprocessingml.document`, PDF: `application/pdf`) are recorded; all other types are silently skipped with no error.

3. **Given** the Drive API returns a rate-limit error (HTTP 429),
   **when** sync is in progress,
   **then** the call is retried with exponential backoff via `google.api_core.retry.Retry` (deadline 300s); sync does not abort on transient errors.

4. **Given** sync has already run and no files have changed,
   **when** sync runs again,
   **then** existing SQLite file records are upserted (keyed on `source_file_id`) — no duplicates are created; a renamed file updates `filename` without losing its record.

5. **And** all Drive API calls go through `rag_nord/ingestion/drive.py`; `scripts/drive_sync.py` is a thin CLI wrapper with no business logic.

6. **And** the README `Configuration Reference` section is updated to document: changing `DRIVE_FOLDER_ID` requires re-running the full pipeline (`drive_sync.py → convert_and_chunk.py → embed_index.py`).

## Tasks / Subtasks

- [x] Task 1: Implement `rag_nord/ingestion/drive.py` (AC: 1, 2, 3, 4, 5)
  - [x] Define `SUPPORTED_MIME_TYPES` set: Google Docs, DOCX, PDF
  - [x] `build_service()` — builds the Drive v3 service from `settings.DRIVE_CREDENTIALS_FILE` using OAuth2 `InstalledAppFlow`; caches token to `token.json` (gitignored); returns authenticated `googleapiclient.discovery.Resource`
  - [x] `_list_files(service, folder_id, folder_path, retry)` — private recursive generator; calls `files().list()` with `q="'<folder_id>' in parents and trashed=false"`, `fields="files(id,name,mimeType,modifiedTime,webViewLink),nextPageToken"`, handles pagination; recurses into sub-folders (mime `application/vnd.google-apps.folder`); wraps each API call with the passed `retry` object; yields `FileRecord` for each supported-mime file
  - [x] `sync_drive(service)` → `list[FileRecord]` — public function; creates `Retry(predicate=retry.if_transient_error, deadline=300.0)`; calls `_list_files(service, settings.DRIVE_FOLDER_ID, "", retry)`; calls `store.upsert_file(record)` for each yielded record; returns total list; logs progress with `structlog`

- [x] Task 2: Rewrite `scripts/drive_sync.py` as a thin CLI wrapper (AC: 5)
  - [x] Remove `NotImplementedError` stub
  - [x] `main()` — calls `build_service()`, then `sync_drive(service)`; logs summary (total files discovered, per-mime breakdown)
  - [x] `if __name__ == "__main__": main()` guard
  - [x] No business logic — all logic stays in `rag_nord/ingestion/drive.py`

- [x] Task 3: Write `tests/test_drive.py` (AC: 1, 2, 3, 4)
  - [x] Test mime filtering: given a mocked file list containing one supported and one unsupported type, only the supported type is yielded
  - [x] Test recursive traversal: given a folder response containing a sub-folder, verify `_list_files` recurses into it and yields files from both levels
  - [x] Test pagination: given a mock returning `nextPageToken` on first page, verify second page is fetched
  - [x] Test upsert delegation: `sync_drive` calls `store.upsert_file` for each discovered file; verify call count matches discovered file count
  - [x] Test idempotency: running `sync_drive` twice with the same mock data does not raise and leaves SQLite with exactly one row per file
  - [x] All tests mock the Drive API — **never** call real Drive API in tests; use `unittest.mock.MagicMock` or `pytest-mock`
  - [x] Patch `store.upsert_file` to avoid writing to real DB in Drive tests

- [x] Task 4: Update `README.md` Configuration Reference (AC: 6)
  - [x] Add a note under `DRIVE_FOLDER_ID` that changing it requires re-running the full pipeline: `drive_sync.py → convert_and_chunk.py → embed_index.py`

## Dev Notes

### ⚠️ Critical Architecture Constraints

- **`scripts/drive_sync.py` is a CLI wrapper only** — all business logic (API calls, filtering, upsert) lives in `rag_nord/ingestion/drive.py`. The script calls `build_service()` then `sync_drive()` and logs the summary. Nothing else.
- **`store.upsert_file` is the only allowed write path** — `drive.py` must import `from rag_nord.metadata import store` and call `store.upsert_file(record)`. No raw SQL anywhere in `drive.py`.
- **Citation provenance chain starts here** — `web_view_link`, `filename`, and `source_file_id` captured in this story flow intact through the entire pipeline to displayed citations (architecture Constraint 1). Missing or wrong values here break attribution irrecoverably.
- **`format_priority` set in this story** — values: `1` for Google Docs, `2` for DOCX, `3` for PDF. Story 2.2 dedup reads this field. Set it correctly here.
- **`suppressed` defaults to `0`** — drive.py sets `suppressed=0` on all discovered files. Story 2.2 (`dedup.py`) updates it to `1` for lower-priority duplicates.

### Google Drive API — OAuth2 Flow

The project uses OAuth2 user credentials (not service account). Pattern from google-auth-oauthlib:

```python
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
import os

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
TOKEN_PATH = "token.json"  # gitignored

def build_service():
    creds = None
    if os.path.exists(TOKEN_PATH):
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                settings.DRIVE_CREDENTIALS_FILE, SCOPES
            )
            creds = flow.run_local_server(port=0)
        with open(TOKEN_PATH, "w") as f:
            f.write(creds.to_json())
    return build("drive", "v3", credentials=creds)
```

### Drive API — Files List Pattern

```python
from google.api_core import retry as google_retry

_RETRY = google_retry.Retry(
    predicate=google_retry.if_transient_error,
    deadline=300.0,
)

# Fields to request — only what we need (reduces quota cost)
FIELDS = "files(id,name,mimeType,modifiedTime,webViewLink),nextPageToken"

def _list_files(service, folder_id: str, folder_path: str, retry):
    page_token = None
    while True:
        resp = retry(service.files().list)(
            q=f"'{folder_id}' in parents and trashed=false",
            fields=FIELDS,
            pageToken=page_token,
        ).execute()
        for item in resp.get("files", []):
            if item["mimeType"] == "application/vnd.google-apps.folder":
                sub_path = f"{folder_path}/{item['name']}".lstrip("/")
                yield from _list_files(service, item["id"], sub_path, retry)
            elif item["mimeType"] in SUPPORTED_MIME_TYPES:
                yield FileRecord(
                    source_file_id=item["id"],
                    filename=item["name"],
                    mime_type=item["mimeType"],
                    modified_time=item["modifiedTime"],
                    folder_path=folder_path or "/",
                    web_view_link=item.get("webViewLink", ""),
                    format_priority=_mime_to_priority(item["mimeType"]),
                    suppressed=0,
                )
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
```

### Format Priority Mapping

```python
_MIME_PRIORITY = {
    "application/vnd.google-apps.document": 1,   # Google Doc — highest
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": 2,  # DOCX
    "application/pdf": 3,                          # PDF — lowest
}

def _mime_to_priority(mime: str) -> int:
    return _MIME_PRIORITY[mime]  # KeyError = unsupported type, should never reach here
```

### Retry Wrapping Pattern

`google.api_core.retry.Retry` is a transitive dependency of `google-api-python-client` — zero extra deps needed. The retry object wraps a *callable* (the `.execute()` call, not the request builder):

```python
# Correct:
resp = retry(service.files().list(q=..., fields=...)).execute()

# Also acceptable (wraps the bound method before calling):
list_fn = service.files().list
resp = retry(list_fn)(q=..., fields=...).execute()
```

### Testing Pattern — Mocking Drive API

Never call real Drive API. Mock `service.files().list().execute()`:

```python
from unittest.mock import MagicMock, patch
import pytest

@pytest.fixture
def mock_service():
    svc = MagicMock()
    return svc

def _make_list_response(files, next_token=None):
    resp = {"files": files}
    if next_token:
        resp["nextPageToken"] = next_token
    return resp

def test_mime_filtering(mock_service):
    mock_service.files().list().execute.return_value = _make_list_response([
        {"id": "doc1", "name": "Rules.docx", "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "modifiedTime": "2026-01-01T00:00:00Z", "webViewLink": "https://drive.google.com/..."},
        {"id": "xls1", "name": "Budget.xlsx", "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "modifiedTime": "2026-01-01T00:00:00Z", "webViewLink": "https://drive.google.com/..."},
    ])
    from rag_nord.ingestion.drive import _list_files, _RETRY
    results = list(_list_files(mock_service, "folder-id", "", _RETRY))
    assert len(results) == 1
    assert results[0].filename == "Rules.docx"
```

> **Important:** `_list_files` calls `retry(service.files().list)(...)` not `service.files().list(...)` directly. In tests, pass `lambda f: f` as the retry argument OR set up the mock chain correctly. Simplest approach: define a no-op `identity_retry = lambda fn: fn` and use it in unit tests.

### Test Isolation — Patching store

`drive.py` calls `store.upsert_file(record)` inside `sync_drive`. In unit tests, patch it:

```python
from unittest.mock import patch, MagicMock

def test_upsert_delegation(mock_service):
    # Set up mock to return one file
    mock_service.files().list().execute.return_value = _make_list_response([
        {"id": "f1", "name": "Lore.pdf", "mimeType": "application/pdf",
         "modifiedTime": "2026-01-01T00:00:00Z", "webViewLink": "https://example.com"},
    ])
    with patch("rag_nord.ingestion.drive.store") as mock_store:
        from rag_nord.ingestion.drive import sync_drive
        with patch("rag_nord.ingestion.drive.build_service", return_value=mock_service):
            records = sync_drive(mock_service)
    assert mock_store.upsert_file.call_count == 1
```

### `token.json` — Gitignore

`token.json` must be in `.gitignore`. Verify it's covered (the existing entry `*.json` at root OR an explicit `token.json` line). If not present, add it.

### `format_priority` Contract with Story 2.2

Story 2.2 (`dedup.py`) reads `format_priority` from SQLite. The mapping must match exactly:
- `1` = Google Doc (canonical, highest priority)
- `2` = DOCX
- `3` = PDF (lowest priority)

Any deviation breaks dedup silently.

### Structlog Usage

Use `structlog.get_logger()` for logging in `drive.py`:

```python
import structlog
log = structlog.get_logger()

log.info("drive_sync.start", folder_id=settings.DRIVE_FOLDER_ID)
log.info("drive_sync.file_discovered", source_file_id=..., filename=..., mime_type=...)
log.info("drive_sync.complete", total_files=len(records))
```

### Learnings from Story 1.2 / 2.0

- `from config.settings import settings` is the **only** allowed way to read env vars. Never use `os.environ.get()` directly in `drive.py`.
- `from rag_nord.metadata import store` — import the module, call `store.upsert_file(record)`. Do not import `upsert_file` directly (makes patching harder in tests).
- Module-level singletons (like `settings`) run at import. Keep `build_service()` as a callable — don't call it at module level or tests break.
- `rag_nord/ingestion/__init__.py` is empty — no changes needed, just create `drive.py` inside.

### Project Structure Notes

- `rag_nord/ingestion/drive.py` — **NEW** (this story)
- `scripts/drive_sync.py` — **UPDATE** (replace stub with CLI wrapper)
- `tests/test_drive.py` — **NEW** (this story)
- `README.md` — **UPDATE** (add pipeline re-run note under DRIVE_FOLDER_ID)
- `token.json` — generated at runtime (must be gitignored, never committed)

### References

- [Source: architecture.md#Component Constraint 1] — Citation provenance chain must survive intact from Drive API
- [Source: architecture.md#Gap 2 — NFR-I1] — `google.api_core.retry.Retry(predicate=retry.if_transient_error, deadline=300.0)` is the prescribed backoff implementation
- [Source: architecture.md#Decision 9 — Drive sync cadence] — upsert keyed on `source_file_id`; renames update `filename` without losing chunk history
- [Source: architecture.md#Data Flow — Ingest path] — `drive_sync.py → ingestion/drive.py → metadata/store.py` is the prescribed call chain
- [Source: architecture.md#Data Ownership Boundaries] — `store.py` is sole SQLite owner; `drive.py` must call `store.upsert_file`, never raw SQL
- [Source: epics.md#Story 2.1] — Acceptance criteria (verbatim)
- [Source: prd.md#FR1] — Recursive Drive traversal including nested subfolders
- [Source: prd.md#FR2] — Only supported mime types processed; all others silently skipped
- [Source: prd.md#FR3] — Drive metadata captured: fileId, filename, mimeType, modifiedTime, folder path, webViewLink
- [Source: architecture.md#Technology Choices] — `google-api-python-client` is the prescribed Drive client library

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6

### Debug Log References

One fix required: `retry(request).execute()` pattern is wrong — `google.api_core.Retry` wraps a callable, not an HttpRequest. Correct pattern: `retry(request.execute)()`. Fixed and all tests green.

Also fixed 2 pre-existing regressions in `test_settings.py::TestMissingRequiredVars` — tests were broken by user populating `.env` with real credentials. Added `monkeypatch.chdir(tmp_path)` to prevent pydantic-settings from reading the `.env` file in the project root.

### Completion Notes List

- RED: 20 tests written across 5 classes (MimeFiltering, FileRecordFields, RecursiveTraversal, Pagination, SyncDrive) — all confirmed failing before implementation
- GREEN: `rag_nord/ingestion/drive.py` created with `SUPPORTED_MIME_TYPES`, `_RETRY`, `build_service()`, `_list_files()` (recursive generator with pagination), `sync_drive()` (upsert + structlog)
- Retry pattern: `retry(request.execute)()` — wraps the `.execute` bound method, not the HttpRequest object
- `format_priority` values: 1=Google Doc, 2=DOCX, 3=PDF — ready for Story 2.2 dedup
- `suppressed=0` default on all records — Story 2.2 dedup.py sets to 1 for lower-priority dups
- `scripts/drive_sync.py` rewritten as thin CLI wrapper (no business logic)
- README updated with pipeline re-run note for `DRIVE_FOLDER_ID`
- Fixed 2 pre-existing test_settings failures caused by user's `.env` file being populated
- 52/52 tests pass

### File List

- `rag_nord/ingestion/drive.py` (new)
- `scripts/drive_sync.py` (updated — stub replaced with thin CLI wrapper)
- `tests/test_drive.py` (new — 20 tests)
- `tests/test_settings.py` (updated — `monkeypatch.chdir(tmp_path)` for isolation)
- `README.md` (updated — pipeline re-run note on DRIVE_FOLDER_ID)

### Change Log

- 2026-05-06: Story 2.1 implemented — Drive file discovery & metadata capture (Claude Sonnet 4.6)

## Review Findings

- [x] [Review][Patch] `webViewLink` silently stored as `""` — changed to `item.get("webViewLink")` (None when absent) + log warning [drive.py:_list_files]
- [x] [Review][Patch] `_list_files` unbounded recursion — added `depth`/`max_depth=20` params with early return [drive.py:_list_files]
- [x] [Review][Patch] `folder_id` single-quote injection — added `_validate_drive_id()` regex check before query [drive.py:_validate_drive_id]
- [x] [Review][Patch] `_mime_to_priority` KeyError on unknown MIME — changed to `.get(mime, 999)` [drive.py:_mime_to_priority]
- [x] [Review][Patch] `export_google_doc` retry re-executes consumed HttpRequest — wrapped in `lambda:` so request rebuilds per retry [drive.py:export_google_doc]
- [x] [Review][Patch] Corrupt/revoked `token.json` not recovered — wrapped credential load + refresh in try/except with re-auth fallback [drive.py:build_service]
- [x] [Review][Patch] Mime-type aggregation in `drive_sync.py` violated thin-CLI AC — moved counter + breakdown log into `sync_drive()` [drive.py:sync_drive + scripts/drive_sync.py]
- [x] [Review][Defer] `TOKEN_PATH` CWD-relative — same pattern as `.env` (accepted in story 1-2 review); defer to deployment story
- [x] [Review][Defer] `download_binary` loads full file into memory — streaming optimization; out of story scope
- [x] [Review][Defer] No connection pool / thread-local safety — concurrent ingestion not in scope
- [x] [Review][Defer] `INSERT OR REPLACE` on chunks changes rowid — no table currently FK-references chunk_id; defer to Epic 3

