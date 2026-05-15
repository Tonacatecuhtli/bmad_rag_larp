# Story 6.1: SQLite Conversation Store

Status: done

## Story

As a **developer**,
I want a `conversations` and `conversation_messages` schema in `data/metadata.db` with full CRUD in `rag_nord/metadata/store.py`,
so that all conversations and their messages are durably persisted and all other Epic 6 stories have a stable data layer to build on.

## Acceptance Criteria

1. **Given** `store.init_db()` is called on a fresh database,
   **When** the schema is applied,
   **Then** two new tables exist: `conversations` (id TEXT PK, title TEXT, created_at TEXT, updated_at TEXT) and `conversation_messages` (id TEXT PK, conversation_id TEXT FK→conversations.id ON DELETE CASCADE, role TEXT CHECK(role IN ('user','assistant')), content TEXT, citations TEXT, created_at TEXT).

2. **Given** `store.create_conversation()` is called,
   **When** it returns,
   **Then** a new row exists in `conversations` with a UUID id, NULL title, and current UTC ISO-8601 timestamp in both `created_at` and `updated_at`; the new id is returned.

3. **Given** `store.append_message(conversation_id, role, content, citations=None)` is called,
   **When** the message is stored,
   **Then** a new row exists in `conversation_messages` (UUID id, correct role, correct content, citations as JSON string or NULL); `conversations.updated_at` is refreshed to the current UTC timestamp.

4. **Given** `store.update_conversation_title(conversation_id, title)` is called,
   **When** it returns,
   **Then** `conversations.title` holds the new value and `updated_at` is refreshed.

5. **Given** `store.list_conversations()` is called,
   **When** it returns,
   **Then** a list of dicts with keys `id`, `title`, `created_at`, `updated_at` is returned ordered by `updated_at DESC`.

6. **Given** `store.get_conversation_messages(conversation_id)` is called,
   **When** it returns,
   **Then** all messages for that conversation are returned as a list of dicts (`id`, `conversation_id`, `role`, `content`, `citations`, `created_at`) ordered by `created_at ASC`; `citations` is a Python list (deserialized from JSON, or `[]` if NULL).

7. **Given** `store.delete_conversation(conversation_id)` is called,
   **When** it returns,
   **Then** the conversation row and all its messages are removed (CASCADE enforced via `PRAGMA foreign_keys = ON`); function is a no-op if id is not found (no error raised).

8. **Given** `data/chat_history.json` exists when `store.migrate_chat_history_json()` is called,
   **When** it returns,
   **Then** the JSON messages are imported as a single conversation titled "Importierte Unterhaltung", each entry mapped to role/content; the file is renamed to `chat_history.json.migrated`; function is a no-op if the file does not exist.

9. **Given** `init_db()` is called multiple times,
   **When** it completes,
   **Then** it is idempotent — no duplicate tables, no errors on second call (existing `CREATE TABLE IF NOT EXISTS` pattern).

10. **Given** all new store functions,
    **When** `tests/test_store.py` is run,
    **Then** tests cover: schema columns, `create_conversation` returns UUID, `append_message` refreshes `updated_at`, `list_conversations` ordering, `get_conversation_messages` deserialization, `delete_conversation` cascade, and the migration no-op path.

## Tasks / Subtasks

- [x] Task 1: Add new tables to `init_db()` in `rag_nord/metadata/store.py` (AC: 1, 9)
  - [x] Add `CREATE TABLE IF NOT EXISTS conversations` DDL
  - [x] Add `CREATE TABLE IF NOT EXISTS conversation_messages` DDL with FK and role CHECK
  - [x] Add `uuid` and `json` to imports; `datetime`/`timezone` already available pattern in codebase

- [x] Task 2: Implement `create_conversation() -> str` (AC: 2)
  - [x] Generate UUID with `uuid.uuid4()`
  - [x] Use `datetime.now(timezone.utc).isoformat()` for timestamps (matches existing chunker.py pattern)
  - [x] Return the new conversation id

- [x] Task 3: Implement `append_message(conversation_id, role, content, citations=None) -> str` (AC: 3)
  - [x] Generate UUID for message id
  - [x] Serialize citations list to JSON string (or store NULL if None/empty)
  - [x] Update `conversations.updated_at` in same transaction

- [x] Task 4: Implement `update_conversation_title(conversation_id, title) -> None` (AC: 4)
  - [x] Update title + refresh `updated_at` in single statement

- [x] Task 5: Implement `list_conversations() -> list[dict]` (AC: 5)
  - [x] SELECT id, title, created_at, updated_at ORDER BY updated_at DESC
  - [x] Return list of plain dicts (not dataclasses — keeping it simple for UI consumption)

- [x] Task 6: Implement `get_conversation_messages(conversation_id) -> list[dict]` (AC: 6)
  - [x] SELECT all columns ORDER BY created_at ASC
  - [x] Deserialize citations: `json.loads(row["citations"])` or `[]` if NULL

- [x] Task 7: Implement `delete_conversation(conversation_id) -> None` (AC: 7)
  - [x] DELETE FROM conversations WHERE id=? (CASCADE handles messages)
  - [x] No error if not found (rowcount==0 is fine)

- [x] Task 8: Implement `migrate_chat_history_json() -> None` (AC: 8)
  - [x] Guard: return immediately if `data/chat_history.json` does not exist
  - [x] Read JSON: list of `{"role": ..., "content": ...}` dicts (existing chat_history format)
  - [x] Create conversation titled "Importierte Unterhaltung"
  - [x] Append each message preserving role/content; use file mtime as synthetic timestamp if needed
  - [x] Rename file to `chat_history.json.migrated`
  - [x] Log `store.migration_complete` with message count

- [x] Task 9: Add tests to `tests/test_store.py` (AC: 10)
  - [x] Use existing `tmp_store` fixture pattern (monkeypatch DB_PATH to tmp_path)
  - [x] `TestConversationSchema`: new tables + columns + FK present
  - [x] `TestCreateConversation`: returns valid UUID, row exists, timestamps set
  - [x] `TestAppendMessage`: message stored, citations deserialized, updated_at refreshed
  - [x] `TestListConversations`: ordering by updated_at DESC
  - [x] `TestGetConversationMessages`: ordering ASC, citations as list
  - [x] `TestDeleteConversation`: cascade removes messages, no-op on missing id
  - [x] `TestMigrateChatHistoryJson`: no-op when file absent; imports and renames when present

### Review Findings

- [x] [Review][Patch] `migrate_chat_history_json` is non-atomic — orphan conversation committed before loop; any `append_message` failure (bad role, missing key, IntegrityError) leaves orphan in DB and unrenamed file, repeating on next call [rag_nord/metadata/store.py:migrate_chat_history_json]
- [x] [Review][Patch] `migrate_chat_history_json` does not validate that JSON root is a list — `json.loads()` can return dict/null, causing `TypeError: string indices must be integers` in the loop, leaving orphan conversation behind [rag_nord/metadata/store.py:migrate_chat_history_json]
- [x] [Review][Patch] Empty `citations=[]` silently coerced to `None` in migration via `entry.get("citations") or None` — empty list should be stored as `"[]"`, not SQL NULL; violates Dev Notes intent [rag_nord/metadata/store.py:migrate_chat_history_json]
- [x] [Review][Defer] Non-deterministic message ordering when two messages share the same microsecond timestamp — `ORDER BY created_at ASC` has no tiebreaker; requires schema change (sequence column or ROWID) — deferred, pre-existing design limitation
- [x] [Review][Defer] `update_conversation_title` has no not-found log warning — inconsistent with `suppress_file` pattern which warns on 0 rowcount — deferred, quality improvement

## Dev Notes

### Critical: Store.py Architecture Rules
- `store.py` is the **sole owner** of `data/metadata.db`. No other module imports `sqlite3` directly.
- All DB access goes through `_get_connection()` context manager — commits on success, rolls back on error.
- `PRAGMA foreign_keys = ON` is set in every connection — CASCADE delete will work correctly.
- `init_db()` is called at module level (bottom of file). New tables will be created on first import after this story ships.

### Timestamp Convention
Use `datetime.now(timezone.utc).isoformat()` — matches `chunker.py:81` exactly. Add `from datetime import datetime, timezone` import (not yet in store.py — currently only in chunker.py).

### UUID Convention
No UUID library currently used in the codebase. Add `import uuid` and use `str(uuid.uuid4())` for all new id generation. Both `conversations.id` and `conversation_messages.id` are UUIDs.

### Citations Storage
`citations` column stores a JSON array string, e.g. `'[{"filename": "Codex.pdf", "page_start": 3}]'`. Serialize with `json.dumps(citations or [])` — store NULL only when explicitly passed as None (not an empty list). Deserialize in `get_conversation_messages` with `json.loads(row["citations"]) if row["citations"] else []`.

### chat_history.json Format
The existing chat history (written by `_save_history()` in `ui/app.py`) is a JSON list of dicts with keys: `role`, `content`, `citations` (list), `error` (str or None), `status_messages` (list). The migration should map `role`/`content`; store `citations` as serialized JSON; ignore `error` and `status_messages`.

**Note:** `data/chat_history.json` does not currently exist in the repo (data/ contains only `chroma/`, `corpus/`, `metadata.db`). The migration is purely defensive.

### No Dataclasses for New Records
Existing `FileRecord` and `ChunkRecord` use `@dataclass`. For the new conversation tables, **use plain dicts** for return values — simpler for the Streamlit UI to consume in Story 6-4, and consistent with the "list of dicts" pattern used by other parts of the system.

### Test Fixture Pattern
Always use the existing `tmp_store` fixture — it patches `DB_PATH` and calls `init_db()`:
```python
@pytest.fixture
def tmp_store(tmp_path, monkeypatch):
    test_db = tmp_path / "test_metadata.db"
    monkeypatch.setattr(store_module, "DB_PATH", test_db)
    store_module.init_db()
    return store_module
```
Do NOT create a new fixture — extend the existing one by just using `tmp_store` in new test classes.

### Init_db Idempotency
The existing `ALTER TABLE` migration pattern (try/except for "duplicate column name") does not apply here — both new tables use `CREATE TABLE IF NOT EXISTS`, which is already idempotent.

### Project Structure Notes
- **Modify only**: `rag_nord/metadata/store.py`, `tests/test_store.py`
- **No new files** needed for this story
- `data/chat_history.json` is gitignored (it's in `data/`) — migration function references it at runtime only

### References
- [Source: rag_nord/metadata/store.py] — `_get_connection`, `init_db`, existing schema, module-level init pattern
- [Source: rag_nord/ingestion/chunker.py:81] — `datetime.now(timezone.utc).isoformat()` timestamp convention
- [Source: tests/test_store.py] — `tmp_store` fixture pattern, schema column verification approach
- [Source: _bmad-output/planning-artifacts/epics.md#Story 6-1] — Acceptance criteria source
- [Source: ui/app.py:_save_history] — `chat_history.json` format for migration

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6

### Debug Log References

No issues encountered. All 9 tasks implemented in single pass.

### Completion Notes List

- Added `import uuid`, `import json`, `from datetime import datetime, timezone` to store.py
- Extended `init_db()` with `conversations` and `conversation_messages` tables (idempotent, FK with CASCADE)
- Implemented all 7 public functions: `create_conversation`, `append_message`, `update_conversation_title`, `list_conversations`, `get_conversation_messages`, `delete_conversation`, `migrate_chat_history_json`
- Added 36 new tests across 7 test classes — all 61 tests in test_store.py pass
- 1 pre-existing failure in test_settings.py (local .env override, unrelated to this story)
- No new dependencies required

### File List

- `rag_nord/metadata/store.py` (modify)
- `tests/test_store.py` (modify)

### Change Log

- 2026-05-15: Story 6.1 implemented — SQLite conversation store with full CRUD and migration function
