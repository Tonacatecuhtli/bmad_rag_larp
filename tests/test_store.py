"""Tests for rag_nord/metadata/store.py — schema, upsert idempotency, atomicity."""
import sqlite3
from dataclasses import replace

import pytest

import rag_nord.metadata.store as store_module
from rag_nord.metadata.store import ChunkRecord, FileRecord


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def tmp_store(tmp_path, monkeypatch):
    """Redirect store DB to a temp path; recreate schema in isolation."""
    test_db = tmp_path / "test_metadata.db"
    monkeypatch.setattr(store_module, "DB_PATH", test_db)
    store_module.init_db()
    return store_module


def make_file(source_file_id="file-001", **kwargs) -> FileRecord:
    defaults = dict(
        source_file_id=source_file_id,
        filename="Codex I.pdf",
        mime_type="application/pdf",
        modified_time="2026-01-01T00:00:00Z",
        folder_path="Regelwerk",
        web_view_link="https://drive.google.com/file/d/file-001/view",
        format_priority=3,
        suppressed=0,
    )
    defaults.update(kwargs)
    return FileRecord(**defaults)


def make_chunk(source_file_id="file-001", chunk_index=0, **kwargs) -> ChunkRecord:
    defaults = dict(
        chunk_id=f"{source_file_id}_{chunk_index:04d}",
        source_file_id=source_file_id,
        filename="Codex I.pdf",
        web_view_link="https://drive.google.com/file/d/file-001/view",
        page_number=1,
        chunk_index=chunk_index,
        token_count=120,
        content_hash="abc123def456" * 4,  # 48-char placeholder hash
        ingest_timestamp="2026-05-06T20:00:00Z",
        chunk_text="Dies ist ein Beispieltext für den ersten Chunk.",
    )
    defaults.update(kwargs)
    return ChunkRecord(**defaults)


# ── Schema tests ──────────────────────────────────────────────────────────────

class TestSchema:
    def test_files_table_exists(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        conn.close()
        assert "files" in tables

    def test_chunks_table_exists(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        conn.close()
        assert "chunks" in tables

    def test_files_columns(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(files)").fetchall()}
        conn.close()
        required = {"source_file_id", "filename", "mime_type", "modified_time",
                    "folder_path", "web_view_link", "format_priority", "suppressed"}
        assert required <= cols

    def test_chunks_columns(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(chunks)").fetchall()}
        conn.close()
        required = {"chunk_id", "source_file_id", "filename", "web_view_link",
                    "page_number", "chunk_index", "token_count", "content_hash",
                    "ingest_timestamp", "chunk_text"}
        assert required <= cols

    def test_init_db_is_idempotent(self, tmp_store):
        """Calling init_db() twice must not raise or duplicate tables."""
        tmp_store.init_db()
        tmp_store.init_db()
        conn = sqlite3.connect(tmp_store.DB_PATH)
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        conn.close()
        assert tables.count("files") == 1
        assert tables.count("chunks") == 1


# ── File upsert tests ─────────────────────────────────────────────────────────

class TestUpsertFile:
    def test_insert_file(self, tmp_store):
        tmp_store.upsert_file(make_file())
        conn = sqlite3.connect(tmp_store.DB_PATH)
        rows = conn.execute("SELECT * FROM files").fetchall()
        conn.close()
        assert len(rows) == 1

    def test_upsert_file_no_duplicate(self, tmp_store):
        """Upserting the same source_file_id twice must not create a duplicate row."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_file(make_file())
        conn = sqlite3.connect(tmp_store.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        conn.close()
        assert count == 1

    def test_upsert_file_updates_fields(self, tmp_store):
        """Second upsert with updated filename must overwrite, not append."""
        tmp_store.upsert_file(make_file(filename="Old Name.pdf"))
        tmp_store.upsert_file(make_file(filename="New Name.pdf"))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT filename FROM files WHERE source_file_id='file-001'").fetchone()
        conn.close()
        assert row[0] == "New Name.pdf"

    def test_upsert_file_preserves_suppressed_flag(self, tmp_store):
        """Re-upserting a suppressed file must NOT reset suppressed back to 0."""
        tmp_store.upsert_file(make_file())
        # Manually suppress the file
        tmp_store.suppress_file("file-001")
        conn = sqlite3.connect(tmp_store.DB_PATH)
        suppressed = conn.execute(
            "SELECT suppressed FROM files WHERE source_file_id='file-001'"
        ).fetchone()[0]
        conn.close()
        assert suppressed == 1, "suppress_file should set suppressed=1"

        # Simulate a re-sync: upsert with updated filename (suppressed=0 in record)
        tmp_store.upsert_file(make_file(filename="Renamed.pdf"))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute(
            "SELECT filename, suppressed FROM files WHERE source_file_id='file-001'"
        ).fetchone()
        conn.close()
        assert row[0] == "Renamed.pdf", "filename should be updated by upsert"
        assert row[1] == 1, "suppressed flag must survive re-sync upsert"

    def test_citation_fields_present(self, tmp_store):
        """web_view_link and filename must be stored correctly for citations."""
        rec = make_file(
            web_view_link="https://drive.google.com/file/d/xyz/view",
            filename="Lore Kompendium.pdf",
        )
        tmp_store.upsert_file(rec)
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute(
            "SELECT filename, web_view_link FROM files WHERE source_file_id='file-001'"
        ).fetchone()
        conn.close()
        assert row[0] == "Lore Kompendium.pdf"
        assert row[1] == "https://drive.google.com/file/d/xyz/view"


# ── Chunk upsert tests ────────────────────────────────────────────────────────

class TestUpsertChunk:
    def test_insert_chunk(self, tmp_store):
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk())
        conn = sqlite3.connect(tmp_store.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        conn.close()
        assert count == 1

    def test_upsert_chunk_no_duplicate(self, tmp_store):
        """Same (source_file_id, chunk_index) must not create a duplicate row."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk(chunk_index=0))
        tmp_store.upsert_chunk(make_chunk(chunk_index=0))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        conn.close()
        assert count == 1

    def test_upsert_chunk_updates_content_hash(self, tmp_store):
        """Re-ingest of same chunk position must update content_hash."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk(content_hash="oldhash" * 6))
        tmp_store.upsert_chunk(make_chunk(content_hash="newhash" * 6))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT content_hash FROM chunks").fetchone()
        conn.close()
        assert row[0] == "newhash" * 6

    def test_chunk_citation_fields(self, tmp_store):
        """filename, web_view_link, page_number must all be stored on chunk."""
        tmp_store.upsert_file(make_file())
        chunk = make_chunk(
            page_number=14,
            web_view_link="https://drive.google.com/file/d/file-001/view",
            filename="Codex I.pdf",
        )
        tmp_store.upsert_chunk(chunk)
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute(
            "SELECT filename, web_view_link, page_number FROM chunks"
        ).fetchone()
        conn.close()
        assert row[0] == "Codex I.pdf"
        assert "drive.google.com" in row[1]
        assert row[2] == 14

    def test_chunk_page_number_nullable(self, tmp_store):
        """page_number may be NULL for Google Docs (no page concept)."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk(page_number=None))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT page_number FROM chunks").fetchone()
        conn.close()
        assert row[0] is None

    def test_multiple_chunks_different_indexes(self, tmp_store):
        """Different chunk_indexes for same file must all be stored."""
        tmp_store.upsert_file(make_file())
        for i in range(5):
            tmp_store.upsert_chunk(make_chunk(chunk_index=i))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        conn.close()
        assert count == 5

    def test_chunk_text_stored_and_retrieved(self, tmp_store):
        """chunk_text must be persisted and returned correctly."""
        tmp_store.upsert_file(make_file())
        text = "Der Magier wirkte einen mächtigen Zauber."
        tmp_store.upsert_chunk(make_chunk(chunk_text=text))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT chunk_text FROM chunks").fetchone()
        conn.close()
        assert row[0] == text

    def test_chunk_text_updated_on_upsert(self, tmp_store):
        """Re-ingesting the same chunk position must update chunk_text."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk(chunk_text="old text"))
        tmp_store.upsert_chunk(make_chunk(chunk_text="new text"))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT chunk_text FROM chunks").fetchone()
        conn.close()
        assert row[0] == "new text"


# ── get_all_chunks tests ──────────────────────────────────────────────────────

class TestGetAllChunks:
    def test_get_all_chunks_empty(self, tmp_store):
        """Returns empty list when no chunks exist."""
        result = tmp_store.get_all_chunks()
        assert result == []

    def test_get_all_chunks_returns_all(self, tmp_store):
        """Returns one ChunkRecord per row in chunks table."""
        tmp_store.upsert_file(make_file())
        for i in range(3):
            tmp_store.upsert_chunk(make_chunk(chunk_index=i,
                                              chunk_text=f"chunk text {i}"))
        chunks = tmp_store.get_all_chunks()
        assert len(chunks) == 3

    def test_get_all_chunks_preserves_chunk_text(self, tmp_store):
        """chunk_text field must survive the round-trip through SQLite."""
        tmp_store.upsert_file(make_file())
        text = "Regelwerk Kapitel Drei"
        tmp_store.upsert_chunk(make_chunk(chunk_text=text))
        chunks = tmp_store.get_all_chunks()
        assert chunks[0].chunk_text == text

    def test_get_all_chunks_returns_chunk_records(self, tmp_store):
        """Each item in the list is a ChunkRecord with all expected fields."""
        from rag_nord.metadata.store import ChunkRecord
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk())
        chunks = tmp_store.get_all_chunks()
        assert isinstance(chunks[0], ChunkRecord)
        assert chunks[0].chunk_id == "file-001_0000"
        assert chunks[0].source_file_id == "file-001"


# ── Atomicity tests ───────────────────────────────────────────────────────────

class TestAtomicity:
    def test_rollback_on_exception(self, tmp_store):
        """A forced exception inside _get_connection must roll back the write."""
        with pytest.raises(RuntimeError):
            with tmp_store._get_connection() as conn:
                conn.execute(
                    "INSERT INTO files (source_file_id, filename, mime_type, "
                    "modified_time, folder_path, web_view_link, format_priority, suppressed) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("file-forced", "Forced.pdf", "application/pdf",
                     "2026-01-01T00:00:00Z", "Root", "https://example.com", 3, 0),
                )
                raise RuntimeError("forced rollback")

        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute(
            "SELECT source_file_id FROM files WHERE source_file_id='file-forced'"
        ).fetchone()
        conn.close()
        assert row is None, "Rolled-back write must not persist"


# ── suppress_file tests ───────────────────────────────────────────────────────

class TestSuppressFile:
    def test_suppress_file_sets_flag(self, tmp_store):
        tmp_store.upsert_file(make_file())
        tmp_store.suppress_file("file-001")
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT suppressed FROM files WHERE source_file_id='file-001'").fetchone()
        conn.close()
        assert row[0] == 1

    def test_suppress_file_unknown_id_logs_warning(self, tmp_store):
        """suppress_file on a non-existent ID must log a warning, not raise."""
        from unittest.mock import patch
        with patch.object(tmp_store, "log") as mock_log:
            tmp_store.suppress_file("does-not-exist")
        mock_log.warning.assert_called_once()


# ── Conversation schema tests ─────────────────────────────────────────────────

class TestConversationSchema:
    def test_conversations_table_exists(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        conn.close()
        assert "conversations" in tables

    def test_conversation_messages_table_exists(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        conn.close()
        assert "conversation_messages" in tables

    def test_conversations_columns(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)").fetchall()}
        conn.close()
        assert {"id", "title", "created_at", "updated_at"} <= cols

    def test_conversation_messages_columns(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_messages)").fetchall()}
        conn.close()
        assert {"id", "conversation_id", "role", "content", "citations", "created_at"} <= cols

    def test_conversation_tables_idempotent(self, tmp_store):
        tmp_store.init_db()
        tmp_store.init_db()
        conn = sqlite3.connect(tmp_store.DB_PATH)
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        conn.close()
        assert tables.count("conversations") == 1
        assert tables.count("conversation_messages") == 1

    def test_role_check_constraint(self, tmp_store):
        """Inserting an invalid role must raise an IntegrityError."""
        conv_id = tmp_store.create_conversation()
        with pytest.raises(sqlite3.IntegrityError):
            with tmp_store._get_connection() as conn:
                import uuid as _uuid
                from datetime import datetime, timezone
                conn.execute(
                    "INSERT INTO conversation_messages (id, conversation_id, role, content, citations, created_at) VALUES (?,?,?,?,?,?)",
                    (str(_uuid.uuid4()), conv_id, "system", "bad role", None, datetime.now(timezone.utc).isoformat()),
                )

    def test_fk_cascade_present(self, tmp_store):
        """Deleting a conversation must remove its messages (FK CASCADE)."""
        conv_id = tmp_store.create_conversation()
        tmp_store.append_message(conv_id, "user", "hello")
        tmp_store.delete_conversation(conv_id)
        conn = sqlite3.connect(tmp_store.DB_PATH)
        conn.execute("PRAGMA foreign_keys = ON")
        count = conn.execute(
            "SELECT COUNT(*) FROM conversation_messages WHERE conversation_id=?", (conv_id,)
        ).fetchone()[0]
        conn.close()
        assert count == 0


# ── create_conversation tests ─────────────────────────────────────────────────

class TestCreateConversation:
    def test_returns_string(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        assert isinstance(conv_id, str)

    def test_returns_valid_uuid(self, tmp_store):
        import uuid as _uuid
        conv_id = tmp_store.create_conversation()
        _uuid.UUID(conv_id)  # raises ValueError if invalid

    def test_row_exists_in_db(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT id FROM conversations WHERE id=?", (conv_id,)).fetchone()
        conn.close()
        assert row is not None

    def test_title_is_null(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT title FROM conversations WHERE id=?", (conv_id,)).fetchone()
        conn.close()
        assert row[0] is None

    def test_timestamps_set(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT created_at, updated_at FROM conversations WHERE id=?", (conv_id,)).fetchone()
        conn.close()
        assert row[0] is not None
        assert row[1] is not None

    def test_multiple_conversations_distinct_ids(self, tmp_store):
        ids = {tmp_store.create_conversation() for _ in range(5)}
        assert len(ids) == 5


# ── append_message tests ──────────────────────────────────────────────────────

class TestAppendMessage:
    def test_message_stored(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        tmp_store.append_message(conv_id, "user", "Guten Tag")
        conn = sqlite3.connect(tmp_store.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM conversation_messages WHERE conversation_id=?", (conv_id,)).fetchone()[0]
        conn.close()
        assert count == 1

    def test_returns_string_uuid(self, tmp_store):
        import uuid as _uuid
        conv_id = tmp_store.create_conversation()
        msg_id = tmp_store.append_message(conv_id, "user", "hello")
        _uuid.UUID(msg_id)

    def test_citations_stored_as_json(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        citations = [{"filename": "Codex.pdf", "page_start": 3}]
        tmp_store.append_message(conv_id, "assistant", "answer", citations=citations)
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT citations FROM conversation_messages WHERE conversation_id=?", (conv_id,)).fetchone()
        conn.close()
        import json as _json
        assert _json.loads(row[0]) == citations

    def test_citations_none_stored_as_null(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        tmp_store.append_message(conv_id, "user", "no cites", citations=None)
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT citations FROM conversation_messages WHERE conversation_id=?", (conv_id,)).fetchone()
        conn.close()
        assert row[0] is None

    def test_updated_at_refreshed(self, tmp_store):
        import time
        conv_id = tmp_store.create_conversation()
        conn = sqlite3.connect(tmp_store.DB_PATH)
        before = conn.execute("SELECT updated_at FROM conversations WHERE id=?", (conv_id,)).fetchone()[0]
        conn.close()
        time.sleep(0.01)
        tmp_store.append_message(conv_id, "user", "msg")
        conn = sqlite3.connect(tmp_store.DB_PATH)
        after = conn.execute("SELECT updated_at FROM conversations WHERE id=?", (conv_id,)).fetchone()[0]
        conn.close()
        assert after >= before

    def test_role_preserved(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        tmp_store.append_message(conv_id, "assistant", "response")
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT role FROM conversation_messages WHERE conversation_id=?", (conv_id,)).fetchone()
        conn.close()
        assert row[0] == "assistant"


# ── list_conversations tests ──────────────────────────────────────────────────

class TestListConversations:
    def test_empty_returns_empty_list(self, tmp_store):
        assert tmp_store.list_conversations() == []

    def test_returns_list_of_dicts(self, tmp_store):
        tmp_store.create_conversation()
        result = tmp_store.list_conversations()
        assert isinstance(result, list)
        assert isinstance(result[0], dict)

    def test_dict_keys(self, tmp_store):
        tmp_store.create_conversation()
        result = tmp_store.list_conversations()
        assert {"id", "title", "created_at", "updated_at"} <= result[0].keys()

    def test_ordered_by_updated_at_desc(self, tmp_store):
        import time
        id1 = tmp_store.create_conversation()
        time.sleep(0.01)
        id2 = tmp_store.create_conversation()
        time.sleep(0.01)
        # Touch id1 to make it most-recently-updated
        tmp_store.append_message(id1, "user", "bump")
        result = tmp_store.list_conversations()
        assert result[0]["id"] == id1
        assert result[1]["id"] == id2


# ── get_conversation_messages tests ──────────────────────────────────────────

class TestGetConversationMessages:
    def test_empty_conversation_returns_empty_list(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        assert tmp_store.get_conversation_messages(conv_id) == []

    def test_messages_returned_in_order(self, tmp_store):
        import time
        conv_id = tmp_store.create_conversation()
        tmp_store.append_message(conv_id, "user", "first")
        time.sleep(0.01)
        tmp_store.append_message(conv_id, "assistant", "second")
        msgs = tmp_store.get_conversation_messages(conv_id)
        assert msgs[0]["content"] == "first"
        assert msgs[1]["content"] == "second"

    def test_citations_deserialized_to_list(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        citations = [{"filename": "Codex.pdf"}]
        tmp_store.append_message(conv_id, "assistant", "ans", citations=citations)
        msgs = tmp_store.get_conversation_messages(conv_id)
        assert msgs[0]["citations"] == citations

    def test_null_citations_returns_empty_list(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        tmp_store.append_message(conv_id, "user", "no cites", citations=None)
        msgs = tmp_store.get_conversation_messages(conv_id)
        assert msgs[0]["citations"] == []

    def test_dict_keys_present(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        tmp_store.append_message(conv_id, "user", "hello")
        msg = tmp_store.get_conversation_messages(conv_id)[0]
        assert {"id", "conversation_id", "role", "content", "citations", "created_at"} <= msg.keys()

    def test_unknown_conversation_returns_empty_list(self, tmp_store):
        assert tmp_store.get_conversation_messages("nonexistent-id") == []


# ── delete_conversation tests ─────────────────────────────────────────────────

class TestDeleteConversation:
    def test_deletes_conversation_row(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        tmp_store.delete_conversation(conv_id)
        assert tmp_store.list_conversations() == []

    def test_cascade_deletes_messages(self, tmp_store):
        conv_id = tmp_store.create_conversation()
        tmp_store.append_message(conv_id, "user", "hello")
        tmp_store.delete_conversation(conv_id)
        assert tmp_store.get_conversation_messages(conv_id) == []

    def test_noop_on_missing_id(self, tmp_store):
        """Deleting a non-existent id must not raise."""
        tmp_store.delete_conversation("does-not-exist")

    def test_does_not_delete_other_conversations(self, tmp_store):
        id1 = tmp_store.create_conversation()
        id2 = tmp_store.create_conversation()
        tmp_store.delete_conversation(id1)
        remaining = [c["id"] for c in tmp_store.list_conversations()]
        assert id2 in remaining
        assert id1 not in remaining


# ── migrate_chat_history_json tests ──────────────────────────────────────────

class TestMigrateChatHistoryJson:
    def test_noop_when_file_absent(self, tmp_store, tmp_path, monkeypatch):
        """No conversations created and no error when chat_history.json is missing."""
        monkeypatch.chdir(tmp_path)
        tmp_store.migrate_chat_history_json()
        assert tmp_store.list_conversations() == []

    def test_noop_when_json_root_is_not_a_list(self, tmp_store, tmp_path, monkeypatch):
        """No conversations created and no error when JSON root is not a list."""
        import json as _json
        monkeypatch.chdir(tmp_path)
        chat_path = tmp_path / "data" / "chat_history.json"
        chat_path.parent.mkdir(parents=True)
        chat_path.write_text(_json.dumps({"role": "user", "content": "oops"}), encoding="utf-8")
        tmp_store.migrate_chat_history_json()
        assert tmp_store.list_conversations() == []
        assert chat_path.exists(), "file must not be renamed when migration is skipped"

    def test_imports_messages(self, tmp_store, tmp_path, monkeypatch):
        import json as _json
        monkeypatch.chdir(tmp_path)
        chat_path = tmp_path / "data" / "chat_history.json"
        chat_path.parent.mkdir(parents=True)
        entries = [
            {"role": "user", "content": "Was ist Shadowrun?", "citations": [], "error": None, "status_messages": []},
            {"role": "assistant", "content": "Shadowrun ist ein...", "citations": [{"filename": "SR.pdf"}], "error": None, "status_messages": []},
        ]
        chat_path.write_text(_json.dumps(entries), encoding="utf-8")
        tmp_store.migrate_chat_history_json()
        convs = tmp_store.list_conversations()
        assert len(convs) == 1
        assert convs[0]["title"] == "Importierte Unterhaltung"
        msgs = tmp_store.get_conversation_messages(convs[0]["id"])
        assert len(msgs) == 2
        assert msgs[0]["role"] == "user"
        assert msgs[0]["citations"] == [], "empty list citations must survive round-trip"
        assert msgs[1]["citations"] == [{"filename": "SR.pdf"}]

    def test_bad_role_is_atomic_no_orphan(self, tmp_store, tmp_path, monkeypatch):
        """An invalid role in the JSON must roll back entirely — no orphan conversation."""
        import json as _json
        monkeypatch.chdir(tmp_path)
        chat_path = tmp_path / "data" / "chat_history.json"
        chat_path.parent.mkdir(parents=True)
        entries = [
            {"role": "user", "content": "hello"},
            {"role": "system", "content": "bad role"},  # violates CHECK constraint
        ]
        chat_path.write_text(_json.dumps(entries), encoding="utf-8")
        with pytest.raises(Exception):
            tmp_store.migrate_chat_history_json()
        assert tmp_store.list_conversations() == [], "no orphan conversation after rollback"
        assert chat_path.exists(), "file must not be renamed when migration fails"

    def test_file_renamed_after_migration(self, tmp_store, tmp_path, monkeypatch):
        import json as _json
        monkeypatch.chdir(tmp_path)
        chat_path = tmp_path / "data" / "chat_history.json"
        chat_path.parent.mkdir(parents=True)
        chat_path.write_text(_json.dumps([{"role": "user", "content": "hi", "citations": None}]), encoding="utf-8")
        tmp_store.migrate_chat_history_json()
        assert not chat_path.exists()
        assert (tmp_path / "data" / "chat_history.json.migrated").exists()
