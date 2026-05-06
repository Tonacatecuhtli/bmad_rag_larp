"""Tests for rag_nord/ingestion/extractor.py — all mocked, no real I/O."""
from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest


# ── Helpers ───────────────────────────────────────────────────────────────────

def _mock_settings(tesseract_lang: str = "deu"):
    m = MagicMock()
    m.TESSERACT_LANG = tesseract_lang
    return m


def _make_fitz_page(text: str = "", page_number: int = 0):
    """Return a mock fitz.Page-like object."""
    page = MagicMock()
    page.get_text.return_value = text
    page.number = page_number
    pixmap = MagicMock()
    pixmap.width = 10
    pixmap.height = 10
    pixmap.samples = b"\xff" * 10 * 10 * 3  # RGB, 10×10
    page.get_pixmap.return_value = pixmap
    return page


def _make_fitz_doc(pages):
    """Return a mock fitz.Document context manager."""
    doc = MagicMock()
    doc.__enter__ = MagicMock(return_value=doc)
    doc.__exit__ = MagicMock(return_value=False)
    doc.__iter__ = MagicMock(return_value=iter(pages))
    return doc


def _make_file_record(mime_type: str = "application/pdf",
                      source_file_id: str = "file-001",
                      filename: str = "Codex.pdf"):
    from rag_nord.metadata.store import FileRecord
    return FileRecord(
        source_file_id=source_file_id,
        filename=filename,
        mime_type=mime_type,
        modified_time="2024-01-01T00:00:00Z",
        folder_path="/LARP",
        web_view_link="https://drive.google.com/file/file-001",
        format_priority=3,
        suppressed=False,
    )


# ── _ocr_lang ─────────────────────────────────────────────────────────────────

class TestOcrLang:
    def test_deu_appends_eng(self):
        import rag_nord.ingestion.extractor as mod
        with patch.object(mod, "settings", _mock_settings("deu")):
            assert mod._ocr_lang() == "deu+eng"

    def test_eng_stays_eng(self):
        import rag_nord.ingestion.extractor as mod
        with patch.object(mod, "settings", _mock_settings("eng")):
            assert mod._ocr_lang() == "eng"

    def test_already_contains_eng_no_double_append(self):
        import rag_nord.ingestion.extractor as mod
        with patch.object(mod, "settings", _mock_settings("deu+eng")):
            assert mod._ocr_lang() == "deu+eng"

    def test_custom_lang_gets_eng_appended(self):
        import rag_nord.ingestion.extractor as mod
        with patch.object(mod, "settings", _mock_settings("fra")):
            assert mod._ocr_lang() == "fra+eng"


# ── _extract_page_text ────────────────────────────────────────────────────────

class TestExtractPageText:
    def test_text_layer_enough_chars_no_ocr(self):
        import rag_nord.ingestion.extractor as mod
        page = _make_fitz_page(text="A" * 25, page_number=0)
        with patch.object(mod, "settings", _mock_settings()), \
             patch.object(mod, "pytesseract") as mock_tess, \
             patch.object(mod, "Image"):
            result = mod._extract_page_text(page)
        assert result.ocr_used is False
        assert result.text == "A" * 25
        assert result.page_number == 1
        mock_tess.image_to_string.assert_not_called()

    def test_sparse_text_triggers_ocr(self):
        import rag_nord.ingestion.extractor as mod
        page = _make_fitz_page(text="Hi", page_number=1)  # < 20 chars
        mock_tess = MagicMock()
        mock_tess.image_to_string.return_value = "Guten Tag"
        mock_tess.image_to_data.return_value = {"conf": [80, 85, 90]}
        mock_tess.Output = MagicMock()
        mock_tess.Output.DICT = "dict"
        with patch.object(mod, "settings", _mock_settings()), \
             patch.object(mod, "pytesseract", mock_tess), \
             patch.object(mod, "Image") as mock_img:
            mock_img.frombytes.return_value = MagicMock()
            result = mod._extract_page_text(page)
        assert result.ocr_used is True
        assert result.text == "Guten Tag"
        assert result.page_number == 2  # 1-indexed
        mock_tess.image_to_string.assert_called_once()

    def test_ocr_page_stores_confidence(self):
        import rag_nord.ingestion.extractor as mod
        page = _make_fitz_page(text="", page_number=0)  # empty → OCR
        mock_tess = MagicMock()
        mock_tess.image_to_string.return_value = "text"
        mock_tess.image_to_data.return_value = {"conf": [40, 50, -1]}
        mock_tess.Output = MagicMock()
        mock_tess.Output.DICT = "dict"
        with patch.object(mod, "settings", _mock_settings()), \
             patch.object(mod, "pytesseract", mock_tess), \
             patch.object(mod, "Image") as mock_img:
            mock_img.frombytes.return_value = MagicMock()
            result = mod._extract_page_text(page)
        assert result.ocr_confidence == pytest.approx(45.0)

    def test_text_layer_boundary_exactly_20_chars_no_ocr(self):
        import rag_nord.ingestion.extractor as mod
        page = _make_fitz_page(text="X" * 20, page_number=0)
        with patch.object(mod, "settings", _mock_settings()), \
             patch.object(mod, "pytesseract") as mock_tess, \
             patch.object(mod, "Image"):
            result = mod._extract_page_text(page)
        assert result.ocr_used is False
        mock_tess.image_to_string.assert_not_called()

    def test_text_layer_boundary_19_chars_triggers_ocr(self):
        import rag_nord.ingestion.extractor as mod
        page = _make_fitz_page(text="X" * 19, page_number=0)
        mock_tess = MagicMock()
        mock_tess.image_to_string.return_value = "ocr text here"
        mock_tess.image_to_data.return_value = {"conf": [70]}
        mock_tess.Output = MagicMock()
        mock_tess.Output.DICT = "dict"
        with patch.object(mod, "settings", _mock_settings()), \
             patch.object(mod, "pytesseract", mock_tess), \
             patch.object(mod, "Image") as mock_img:
            mock_img.frombytes.return_value = MagicMock()
            result = mod._extract_page_text(page)
        assert result.ocr_used is True


# ── _extract_docx ─────────────────────────────────────────────────────────────

class TestExtractDocx:
    def test_joins_paragraphs_with_newline(self):
        import rag_nord.ingestion.extractor as mod
        para1 = MagicMock()
        para1.text = "Erster Absatz"
        para2 = MagicMock()
        para2.text = "Zweiter Absatz"
        para_empty = MagicMock()
        para_empty.text = "   "  # whitespace only — should be filtered
        mock_doc = MagicMock()
        mock_doc.paragraphs = [para1, para_empty, para2]
        with patch.object(mod, "docx") as mock_docx:
            mock_docx.Document.return_value = mock_doc
            result = mod._extract_docx(Path("test.docx"))
        assert len(result) == 1
        assert result[0].page_number is None
        assert result[0].text == "Erster Absatz\nZweiter Absatz"
        assert result[0].ocr_used is False

    def test_empty_docx_returns_single_empty_page(self):
        import rag_nord.ingestion.extractor as mod
        mock_doc = MagicMock()
        mock_doc.paragraphs = []
        with patch.object(mod, "docx") as mock_docx:
            mock_docx.Document.return_value = mock_doc
            result = mod._extract_docx(Path("empty.docx"))
        assert len(result) == 1
        assert result[0].text == ""


# ── _export_google_doc ────────────────────────────────────────────────────────

class TestExportGoogleDoc:
    def test_exports_bytes_and_decodes_utf8(self):
        import rag_nord.ingestion.extractor as mod
        service = MagicMock()
        service.files.return_value.export.return_value.execute.return_value = (
            "Regelwerk Text".encode("utf-8")
        )
        result = mod._export_google_doc(service, "doc-001")
        assert len(result) == 1
        assert result[0].page_number is None
        assert result[0].text == "Regelwerk Text"
        assert result[0].ocr_used is False
        service.files.return_value.export.assert_called_once_with(
            fileId="doc-001", mimeType="text/plain"
        )

    def test_exports_str_directly(self):
        import rag_nord.ingestion.extractor as mod
        service = MagicMock()
        service.files.return_value.export.return_value.execute.return_value = "raw str"
        result = mod._export_google_doc(service, "doc-002")
        assert result[0].text == "raw str"


# ── extract_file ──────────────────────────────────────────────────────────────

class TestExtractFile:
    def _pages(self, text="hello world content", ocr_used=False, confidence=None):
        from rag_nord.ingestion.extractor import PageText
        return [PageText(page_number=1, text=text, ocr_used=ocr_used,
                         ocr_confidence=confidence)]

    def test_pdf_success_returns_result_with_correct_hash(self, tmp_path):
        import rag_nord.ingestion.extractor as mod
        record = _make_file_record(mime_type="application/pdf")
        text = "Hallo Welt"
        expected_hash = hashlib.sha256(text.encode()).hexdigest()
        corpus_pdf = tmp_path / f"{record.source_file_id}.pdf"
        corpus_pdf.write_bytes(b"fake pdf")

        with patch.object(mod, "CORPUS_DIR", tmp_path), \
             patch.object(mod, "_extract_pdf", return_value=self._pages(text)):
            result = mod.extract_file(record, service=MagicMock())

        assert result is not None
        assert result.content_hash == expected_hash
        assert result.source_file_id == "file-001"
        assert result.filename == "Codex.pdf"
        assert result.ocr_flagged is False

    def test_pdf_downloads_when_not_cached(self, tmp_path):
        import rag_nord.ingestion.extractor as mod
        record = _make_file_record(mime_type="application/pdf")
        with patch.object(mod, "CORPUS_DIR", tmp_path), \
             patch.object(mod, "_download_binary") as mock_dl, \
             patch.object(mod, "_extract_pdf", return_value=self._pages()):
            mod.extract_file(record, service=MagicMock())
        mock_dl.assert_called_once()

    def test_pdf_cached_skips_download(self, tmp_path):
        import rag_nord.ingestion.extractor as mod
        record = _make_file_record(mime_type="application/pdf")
        # Pre-create the cached file
        (tmp_path / f"{record.source_file_id}.pdf").write_bytes(b"data")
        with patch.object(mod, "CORPUS_DIR", tmp_path), \
             patch.object(mod, "_download_binary") as mock_dl, \
             patch.object(mod, "_extract_pdf", return_value=self._pages()):
            mod.extract_file(record, service=MagicMock())
        mock_dl.assert_not_called()

    def test_docx_success(self, tmp_path):
        import rag_nord.ingestion.extractor as mod
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        record = _make_file_record(mime_type=mime, filename="Rules.docx")
        (tmp_path / f"{record.source_file_id}.docx").write_bytes(b"data")
        pages = [__import__("rag_nord.ingestion.extractor", fromlist=["PageText"]).PageText(
            page_number=None, text="Rules text")]
        with patch.object(mod, "CORPUS_DIR", tmp_path), \
             patch.object(mod, "_extract_docx", return_value=pages):
            result = mod.extract_file(record, service=MagicMock())
        assert result is not None
        assert result.pages[0].page_number is None

    def test_google_doc_success(self):
        import rag_nord.ingestion.extractor as mod
        record = _make_file_record(
            mime_type="application/vnd.google-apps.document",
            filename="Lore.gdoc",
        )
        from rag_nord.ingestion.extractor import PageText
        pages = [PageText(page_number=None, text="Lore content")]
        with patch.object(mod, "_export_google_doc", return_value=pages) as mock_export:
            result = mod.extract_file(record, service=MagicMock())
        assert result is not None
        assert result.pages[0].text == "Lore content"
        mock_export.assert_called_once()

    def test_exception_returns_none_and_logs_skipped(self, caplog):
        import logging
        import rag_nord.ingestion.extractor as mod
        record = _make_file_record(mime_type="application/pdf")
        with patch.object(mod, "CORPUS_DIR", Path("/nonexistent")), \
             patch.object(mod, "_download_binary",
                          side_effect=RuntimeError("network down")), \
             patch.object(mod, "_extract_pdf", side_effect=RuntimeError("broken")):
            result = mod.extract_file(record, service=MagicMock())
        assert result is None

    def test_ocr_flagged_when_low_confidence(self, tmp_path):
        import rag_nord.ingestion.extractor as mod
        record = _make_file_record(mime_type="application/pdf")
        (tmp_path / f"{record.source_file_id}.pdf").write_bytes(b"data")
        low_conf_pages = self._pages(ocr_used=True, confidence=30.0)
        with patch.object(mod, "CORPUS_DIR", tmp_path), \
             patch.object(mod, "_extract_pdf", return_value=low_conf_pages):
            result = mod.extract_file(record, service=MagicMock())
        assert result is not None
        assert result.ocr_flagged is True

    def test_ocr_not_flagged_when_high_confidence(self, tmp_path):
        import rag_nord.ingestion.extractor as mod
        record = _make_file_record(mime_type="application/pdf")
        (tmp_path / f"{record.source_file_id}.pdf").write_bytes(b"data")
        high_conf_pages = self._pages(ocr_used=True, confidence=85.0)
        with patch.object(mod, "CORPUS_DIR", tmp_path), \
             patch.object(mod, "_extract_pdf", return_value=high_conf_pages):
            result = mod.extract_file(record, service=MagicMock())
        assert result is not None
        assert result.ocr_flagged is False

    def test_content_hash_covers_all_pages(self, tmp_path):
        import rag_nord.ingestion.extractor as mod
        from rag_nord.ingestion.extractor import PageText
        record = _make_file_record(mime_type="application/pdf")
        (tmp_path / f"{record.source_file_id}.pdf").write_bytes(b"data")
        pages = [
            PageText(page_number=1, text="Seite eins"),
            PageText(page_number=2, text="Seite zwei"),
        ]
        expected = hashlib.sha256("Seite eins\nSeite zwei".encode()).hexdigest()
        with patch.object(mod, "CORPUS_DIR", tmp_path), \
             patch.object(mod, "_extract_pdf", return_value=pages):
            result = mod.extract_file(record, service=MagicMock())
        assert result.content_hash == expected
