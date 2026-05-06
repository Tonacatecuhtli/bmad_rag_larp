"""Text extraction from PDF, DOCX, and Google Docs.

Returns ExtractionResult with page-level text and content_hash.
Never modifies SQLite — callers are responsible for persistence.
"""
from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import docx
import fitz  # PyMuPDF
import pytesseract
import structlog
from googleapiclient.http import MediaIoBaseDownload
from PIL import Image

from config.settings import settings
from rag_nord.metadata.store import FileRecord

log = structlog.get_logger()

# ── Constants ──────────────────────────────────────────────────────────────────

TEXT_LAYER_MIN_CHARS = 20
OCR_CONFIDENCE_THRESHOLD = 60.0
CORPUS_DIR = Path("data/corpus")

_GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
_SUFFIX = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}


# ── Data structures ────────────────────────────────────────────────────────────

@dataclass
class PageText:
    page_number: Optional[int]
    text: str
    ocr_used: bool = False
    ocr_confidence: Optional[float] = None


@dataclass
class ExtractionResult:
    source_file_id: str
    filename: str
    pages: list[PageText]
    content_hash: str
    ocr_flagged: bool


# ── OCR helpers ────────────────────────────────────────────────────────────────

def _ocr_lang() -> str:
    """Return Tesseract language string; always includes English for mixed pages."""
    lang = settings.TESSERACT_LANG
    if "eng" not in lang:
        return f"{lang}+eng"
    return lang


def _ocr_confidence(img: Image.Image) -> float:
    """Return mean word confidence (0–100) for an image via Tesseract."""
    data = pytesseract.image_to_data(
        img, lang=_ocr_lang(), output_type=pytesseract.Output.DICT
    )
    confs = [c for c in data["conf"] if c != -1]
    return sum(confs) / len(confs) if confs else 0.0


def _extract_page_text(fitz_page) -> PageText:
    """Extract text from a single fitz page; OCR fallback if text layer is thin."""
    text = fitz_page.get_text().strip()
    if len(text) >= TEXT_LAYER_MIN_CHARS:
        return PageText(page_number=fitz_page.number + 1, text=text, ocr_used=False)

    # Scanned page — convert to PIL image and run Tesseract
    pixmap = fitz_page.get_pixmap()
    img = Image.frombytes("RGB", [pixmap.width, pixmap.height], pixmap.samples)
    ocr_text = pytesseract.image_to_string(img, lang=_ocr_lang())
    confidence = _ocr_confidence(img)
    return PageText(
        page_number=fitz_page.number + 1,
        text=ocr_text,
        ocr_used=True,
        ocr_confidence=confidence,
    )


# ── Format extractors ──────────────────────────────────────────────────────────

def _extract_pdf(path: Path) -> list[PageText]:
    """Extract text from all pages of a PDF file."""
    pages = []
    with fitz.open(str(path)) as doc:
        for page in doc:
            pages.append(_extract_page_text(page))
    return pages


def _extract_docx(path: Path) -> list[PageText]:
    """Extract paragraph text from a DOCX file; page_number is None (no page concept)."""
    document = docx.Document(str(path))
    paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
    text = "\n".join(paragraphs)
    return [PageText(page_number=None, text=text)]


def _download_binary(service, file_id: str, dest_path: Path) -> None:
    """Stream a binary file from Drive to dest_path via MediaIoBaseDownload."""
    request = service.files().get_media(fileId=file_id)
    fh = io.BytesIO()
    downloader = MediaIoBaseDownload(fh, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(fh.getvalue())


def _export_google_doc(service, file_id: str) -> list[PageText]:
    """Export a Google Doc as plain text; page_number is None."""
    content = service.files().export(
        fileId=file_id, mimeType="text/plain"
    ).execute()
    text = content.decode("utf-8") if isinstance(content, bytes) else content
    return [PageText(page_number=None, text=text)]


# ── Public entry point ─────────────────────────────────────────────────────────

def extract_file(record: FileRecord, service=None) -> Optional[ExtractionResult]:
    """Extract text from a file record.

    Downloads PDF/DOCX to CORPUS_DIR if not already cached.
    Returns None on any unrecoverable failure — never aborts the caller's loop.
    """
    try:
        if record.mime_type == _GOOGLE_DOC_MIME:
            pages = _export_google_doc(service, record.source_file_id)
        else:
            suffix = _SUFFIX[record.mime_type]
            dest = CORPUS_DIR / f"{record.source_file_id}{suffix}"
            if not dest.exists():
                _download_binary(service, record.source_file_id, dest)
            if record.mime_type == "application/pdf":
                pages = _extract_pdf(dest)
            else:
                pages = _extract_docx(dest)

        full_text = "\n".join(p.text for p in pages)
        content_hash = hashlib.sha256(full_text.encode()).hexdigest()

        ocr_pages = [p for p in pages if p.ocr_used]
        ocr_flagged = False
        if ocr_pages:
            avg_conf = sum(p.ocr_confidence or 0.0 for p in ocr_pages) / len(ocr_pages)
            ocr_flagged = avg_conf < OCR_CONFIDENCE_THRESHOLD

        result = ExtractionResult(
            source_file_id=record.source_file_id,
            filename=record.filename,
            pages=pages,
            content_hash=content_hash,
            ocr_flagged=ocr_flagged,
        )
        status = "ocr_flagged" if ocr_flagged else "success"
        log.info(
            "extractor.file_done",
            status=status,
            filename=record.filename,
            source_file_id=record.source_file_id,
            page_count=len(pages),
            ocr_flagged=ocr_flagged,
        )
        return result

    except Exception as exc:
        log.warning(
            "extractor.file_skipped",
            status="skipped",
            filename=getattr(record, "filename", "unknown"),
            source_file_id=getattr(record, "source_file_id", "unknown"),
            reason=str(exc),
        )
        return None
