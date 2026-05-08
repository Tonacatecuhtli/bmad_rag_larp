"""Tests for rag_nord/ingestion/drive.py — mime filtering, recursion, pagination, upsert, idempotency."""
from collections import Counter
from unittest.mock import MagicMock, call, patch

import pytest

# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_item(file_id, name, mime, web_view_link="https://drive.google.com/file/d/x/view"):
    return {
        "id": file_id,
        "name": name,
        "mimeType": mime,
        "modifiedTime": "2026-01-01T00:00:00.000Z",
        "webViewLink": web_view_link,
    }


def _make_folder_item(folder_id, name):
    return {
        "id": folder_id,
        "name": name,
        "mimeType": "application/vnd.google-apps.folder",
        "modifiedTime": "2026-01-01T00:00:00.000Z",
    }


def _make_response(items, next_token=None):
    resp = {"files": items}
    if next_token:
        resp["nextPageToken"] = next_token
    return resp


def _build_mock_service(pages_by_folder: dict):
    """Build a mock Drive service where each folder_id maps to a list of page responses."""
    svc = MagicMock()

    call_counts = {}  # folder_id → page index

    def files_list_side_effect(**kwargs):
        # Extract folder_id from the q= parameter
        q = kwargs.get("q", "")
        folder_id = q.split("'")[1] if "'" in q else "root"
        call_counts[folder_id] = call_counts.get(folder_id, 0)
        pages = pages_by_folder.get(folder_id, [_make_response([])])
        idx = call_counts[folder_id]
        call_counts[folder_id] += 1
        page = pages[idx] if idx < len(pages) else _make_response([])
        mock_req = MagicMock()
        mock_req.execute.return_value = page
        return mock_req

    svc.files.return_value.list.side_effect = files_list_side_effect
    return svc


# no-op retry: just call the function directly
_NOOP_RETRY = lambda fn: fn


# ── Mime filtering tests ──────────────────────────────────────────────────────

class TestMimeFiltering:
    def test_supported_pdf_is_yielded(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("f1", "Codex.pdf", "application/pdf")]),
        ]})
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert len(results) == 1
        assert results[0].source_file_id == "f1"

    def test_supported_docx_is_yielded(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("f2", "Rules.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]),
        ]})
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert len(results) == 1
        assert results[0].filename == "Rules.docx"

    def test_supported_google_doc_is_yielded(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("f3", "Lore Doc",
                "application/vnd.google-apps.document")]),
        ]})
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert len(results) == 1

    def test_unsupported_xlsx_is_skipped(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([
                _make_item("f1", "Budget.xlsx",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                _make_item("f2", "Codex.pdf", "application/pdf"),
            ]),
        ]})
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert len(results) == 1
        assert results[0].source_file_id == "f2"

    def test_only_unsupported_types_yields_empty(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([
                _make_item("i1", "image.png", "image/png"),
                _make_item("i2", "video.mp4", "video/mp4"),
            ]),
        ]})
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert results == []

    def test_all_three_supported_types_yielded(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([
                _make_item("f1", "Doc", "application/vnd.google-apps.document"),
                _make_item("f2", "File.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
                _make_item("f3", "File.pdf", "application/pdf"),
            ]),
        ]})
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert len(results) == 3


# ── FileRecord field tests ────────────────────────────────────────────────────

class TestFileRecordFields:
    def test_citation_fields_populated(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("abc123", "Regelwerk.pdf", "application/pdf",
                web_view_link="https://drive.google.com/file/d/abc123/view")]),
        ]})
        rec = list(_list_files(svc, "root", "Regelwerk", _NOOP_RETRY))[0]
        assert rec.source_file_id == "abc123"
        assert rec.filename == "Regelwerk.pdf"
        assert rec.web_view_link == "https://drive.google.com/file/d/abc123/view"
        assert rec.folder_path == "Regelwerk"

    def test_format_priority_pdf_is_3(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("f1", "File.pdf", "application/pdf")]),
        ]})
        rec = list(_list_files(svc, "root", "", _NOOP_RETRY))[0]
        assert rec.format_priority == 3

    def test_format_priority_docx_is_2(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("f2", "File.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]),
        ]})
        rec = list(_list_files(svc, "root", "", _NOOP_RETRY))[0]
        assert rec.format_priority == 2

    def test_format_priority_google_doc_is_1(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("f3", "Lore", "application/vnd.google-apps.document")]),
        ]})
        rec = list(_list_files(svc, "root", "", _NOOP_RETRY))[0]
        assert rec.format_priority == 1

    def test_suppressed_defaults_to_zero(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("f1", "File.pdf", "application/pdf")]),
        ]})
        rec = list(_list_files(svc, "root", "", _NOOP_RETRY))[0]
        assert rec.suppressed == 0


# ── Recursive traversal tests ─────────────────────────────────────────────────

class TestRecursiveTraversal:
    def test_recurses_into_subfolder(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({
            "root": [_make_response([
                _make_folder_item("sub1", "Regelwerk"),
                _make_item("f1", "Root.pdf", "application/pdf"),
            ])],
            "sub1": [_make_response([
                _make_item("f2", "Sub.pdf", "application/pdf"),
            ])],
        })
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        ids = {r.source_file_id for r in results}
        assert ids == {"f1", "f2"}

    def test_subfolder_path_is_captured(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({
            "root": [_make_response([_make_folder_item("sub1", "Regelwerk")])],
            "sub1": [_make_response([_make_item("f1", "Codex.pdf", "application/pdf")])],
        })
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert results[0].folder_path == "Regelwerk"

    def test_deeply_nested_subfolder(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({
            "root": [_make_response([_make_folder_item("level1", "A")])],
            "level1": [_make_response([_make_folder_item("level2", "B")])],
            "level2": [_make_response([_make_item("f1", "Deep.pdf", "application/pdf")])],
        })
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert len(results) == 1
        assert results[0].folder_path == "A/B"


# ── Depth guard tests ─────────────────────────────────────────────────────────

class TestDepthGuard:
    def test_stops_at_max_depth(self):
        """_list_files must stop recursing when depth exceeds max_depth."""
        from rag_nord.ingestion.drive import _list_files
        # Build a chain: root → sub1 → sub2 (file inside sub2)
        svc = _build_mock_service({
            "root": [_make_response([_make_folder_item("sub1", "A")])],
            "sub1": [_make_response([_make_folder_item("sub2", "B")])],
            "sub2": [_make_response([_make_item("f1", "Deep.pdf", "application/pdf")])],
        })
        # max_depth=1 allows root→sub1 but stops before sub2
        results = list(_list_files(svc, "root", "", _NOOP_RETRY, max_depth=1))
        assert results == [], "No files should be yielded beyond max_depth"

    def test_normal_depth_within_limit(self):
        """Files within max_depth must still be discovered."""
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({
            "root": [_make_response([_make_folder_item("sub1", "A")])],
            "sub1": [_make_response([_make_item("f1", "File.pdf", "application/pdf")])],
        })
        results = list(_list_files(svc, "root", "", _NOOP_RETRY, max_depth=5))
        assert len(results) == 1


# ── Drive ID validation tests ─────────────────────────────────────────────────

class TestValidateDriveId:
    def test_valid_alphanumeric_id(self):
        from rag_nord.ingestion.drive import _validate_drive_id
        _validate_drive_id("1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs")  # must not raise

    def test_valid_id_with_underscore_and_hyphen(self):
        from rag_nord.ingestion.drive import _validate_drive_id
        _validate_drive_id("abc_123-XYZ")  # must not raise

    def test_id_with_single_quote_raises(self):
        from rag_nord.ingestion.drive import _validate_drive_id
        import pytest
        with pytest.raises(ValueError, match="Invalid Drive folder ID"):
            _validate_drive_id("abc'def")

    def test_id_with_space_raises(self):
        from rag_nord.ingestion.drive import _validate_drive_id
        import pytest
        with pytest.raises(ValueError):
            _validate_drive_id("abc def")


# ── webViewLink absent tests ──────────────────────────────────────────────────

class TestWebViewLinkAbsent:
    def test_missing_webviewlink_yields_none(self):
        """When webViewLink is absent from Drive API response, web_view_link must be None."""
        from rag_nord.ingestion.drive import _list_files
        item = {
            "id": "f1",
            "name": "File.pdf",
            "mimeType": "application/pdf",
            "modifiedTime": "2026-01-01T00:00:00.000Z",
            # webViewLink intentionally omitted
        }
        svc = _build_mock_service({"root": [_make_response([item])]})
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert len(results) == 1
        assert results[0].web_view_link is None




class TestPagination:
    def test_second_page_is_fetched(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("f1", "Page1.pdf", "application/pdf")], next_token="tok1"),
            _make_response([_make_item("f2", "Page2.pdf", "application/pdf")]),
        ]})
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert len(results) == 2
        assert {r.source_file_id for r in results} == {"f1", "f2"}

    def test_three_pages_all_fetched(self):
        from rag_nord.ingestion.drive import _list_files
        svc = _build_mock_service({"root": [
            _make_response([_make_item("f1", "A.pdf", "application/pdf")], next_token="t1"),
            _make_response([_make_item("f2", "B.pdf", "application/pdf")], next_token="t2"),
            _make_response([_make_item("f3", "C.pdf", "application/pdf")]),
        ]})
        results = list(_list_files(svc, "root", "", _NOOP_RETRY))
        assert len(results) == 3


# ── sync_drive tests (upsert delegation, idempotency) ────────────────────────

class TestSyncDrive:
    def _make_single_file_service(self, file_id="f1", name="File.pdf",
                                   mime="application/pdf"):
        return _build_mock_service({"FOLDER": [
            _make_response([_make_item(file_id, name, mime)]),
        ]})

    def test_upsert_called_once_per_file(self):
        from rag_nord.ingestion import drive as drive_mod
        svc = self._make_single_file_service()
        with patch.object(drive_mod, "store") as mock_store, \
             patch.object(drive_mod, "settings") as mock_settings:
            mock_settings.DRIVE_FOLDER_ID = "FOLDER"
            records = drive_mod.sync_drive(svc)
        assert mock_store.upsert_file.call_count == 1

    def test_upsert_called_for_all_files(self):
        from rag_nord.ingestion import drive as drive_mod
        svc = _build_mock_service({"FOLDER": [
            _make_response([
                _make_item("f1", "A.pdf", "application/pdf"),
                _make_item("f2", "B.pdf", "application/pdf"),
                _make_item("f3", "C.pdf", "application/pdf"),
            ]),
        ]})
        with patch.object(drive_mod, "store") as mock_store, \
             patch.object(drive_mod, "settings") as mock_settings:
            mock_settings.DRIVE_FOLDER_ID = "FOLDER"
            records = drive_mod.sync_drive(svc)
        assert mock_store.upsert_file.call_count == 3

    def test_returns_list_of_file_records(self):
        from rag_nord.ingestion import drive as drive_mod
        from rag_nord.metadata.store import FileRecord
        svc = self._make_single_file_service()
        with patch.object(drive_mod, "store") as mock_store, \
             patch.object(drive_mod, "settings") as mock_settings:
            mock_settings.DRIVE_FOLDER_ID = "FOLDER"
            records = drive_mod.sync_drive(svc)
        assert len(records) == 1
        assert isinstance(records[0], FileRecord)

    def test_idempotency_no_error_on_second_run(self, tmp_path, monkeypatch):
        """Running sync_drive twice with same data must not raise."""
        import rag_nord.metadata.store as store_mod
        from rag_nord.ingestion import drive as drive_mod

        test_db = tmp_path / "meta.db"
        monkeypatch.setattr(store_mod, "DB_PATH", test_db)
        store_mod.init_db()

        svc = self._make_single_file_service()
        with patch.object(drive_mod, "store", store_mod), \
             patch.object(drive_mod, "settings") as mock_settings:
            mock_settings.DRIVE_FOLDER_ID = "FOLDER"
            drive_mod.sync_drive(svc)

        svc2 = self._make_single_file_service()
        with patch.object(drive_mod, "store", store_mod), \
             patch.object(drive_mod, "settings") as mock_settings:
            mock_settings.DRIVE_FOLDER_ID = "FOLDER"
            drive_mod.sync_drive(svc2)

        import sqlite3
        conn = sqlite3.connect(test_db)
        count = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        conn.close()
        assert count == 1, "Idempotent upsert must not create duplicate rows"


# ── download_binary tests ─────────────────────────────────────────────────────

class TestDownloadBinary:
    def test_writes_bytes_to_dest_path(self, tmp_path):
        from rag_nord.ingestion import drive as drive_mod
        from unittest.mock import MagicMock, patch

        service = MagicMock()
        dest = tmp_path / "corpus" / "file-001.pdf"

        fake_bytes = b"fake pdf content"
        mock_downloader = MagicMock()
        mock_downloader.next_chunk.return_value = (None, True)

        def fake_frombytes(fh, req):
            fh.write(fake_bytes)
            return mock_downloader

        with patch.object(drive_mod, "MediaIoBaseDownload", side_effect=fake_frombytes), \
             patch.object(drive_mod, "_RETRY", lambda fn: fn):
            service.files.return_value.get_media.return_value = MagicMock()
            drive_mod.download_binary(service, "file-001", dest)

        assert dest.exists()
        assert dest.read_bytes() == fake_bytes

    def test_creates_parent_directories(self, tmp_path):
        from rag_nord.ingestion import drive as drive_mod
        from unittest.mock import MagicMock, patch

        service = MagicMock()
        dest = tmp_path / "deep" / "nested" / "file.pdf"
        assert not dest.parent.exists()

        mock_downloader = MagicMock()
        mock_downloader.next_chunk.return_value = (None, True)

        def fake_frombytes(fh, req):
            fh.write(b"data")
            return mock_downloader

        with patch.object(drive_mod, "MediaIoBaseDownload", side_effect=fake_frombytes), \
             patch.object(drive_mod, "_RETRY", lambda fn: fn):
            drive_mod.download_binary(service, "fid", dest)

        assert dest.parent.exists()
        assert dest.exists()

    def test_calls_get_media_with_file_id(self, tmp_path):
        from rag_nord.ingestion import drive as drive_mod
        from unittest.mock import MagicMock, patch

        service = MagicMock()
        dest = tmp_path / "file.pdf"

        mock_downloader = MagicMock()
        mock_downloader.next_chunk.return_value = (None, True)

        def fake_frombytes(fh, req):
            fh.write(b"x")
            return mock_downloader

        with patch.object(drive_mod, "MediaIoBaseDownload", side_effect=fake_frombytes), \
             patch.object(drive_mod, "_RETRY", lambda fn: fn):
            drive_mod.download_binary(service, "abc-999", dest)

        service.files.return_value.get_media.assert_called_once_with(fileId="abc-999")


# ── export_google_doc tests ───────────────────────────────────────────────────

class TestExportGoogleDoc:
    def test_decodes_bytes_response(self):
        from rag_nord.ingestion import drive as drive_mod
        from unittest.mock import MagicMock, patch

        service = MagicMock()
        service.files.return_value.export.return_value.execute.return_value = (
            "Regelwerk Text".encode("utf-8")
        )
        with patch.object(drive_mod, "_RETRY", lambda fn: fn):
            result = drive_mod.export_google_doc(service, "doc-001")

        assert result == "Regelwerk Text"
        service.files.return_value.export.assert_called_once_with(
            fileId="doc-001", mimeType="text/plain"
        )

    def test_passes_through_str_response(self):
        from rag_nord.ingestion import drive as drive_mod
        from unittest.mock import MagicMock, patch

        service = MagicMock()
        service.files.return_value.export.return_value.execute.return_value = "raw str"
        with patch.object(drive_mod, "_RETRY", lambda fn: fn):
            result = drive_mod.export_google_doc(service, "doc-002")

        assert result == "raw str"

    def test_requests_plain_text_mime_type(self):
        from rag_nord.ingestion import drive as drive_mod
        from unittest.mock import MagicMock, patch

        service = MagicMock()
        service.files.return_value.export.return_value.execute.return_value = b"content"
        with patch.object(drive_mod, "_RETRY", lambda fn: fn):
            drive_mod.export_google_doc(service, "doc-003")

        service.files.return_value.export.assert_called_once_with(
            fileId="doc-003", mimeType="text/plain"
        )
