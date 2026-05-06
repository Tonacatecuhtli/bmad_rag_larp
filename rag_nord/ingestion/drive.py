"""Google Drive v3 client — sole owner of all Drive API interactions.

All other modules must call functions in this module. No other module may
import googleapiclient or hold a Drive service reference directly.
"""
import io
import os
from pathlib import Path
from typing import Generator

import structlog
from google.api_core import retry as google_retry
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

from config.settings import settings
from rag_nord.metadata import store
from rag_nord.metadata.store import FileRecord

log = structlog.get_logger()

# ── Constants ─────────────────────────────────────────────────────────────────

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
TOKEN_PATH = "token.json"

SUPPORTED_MIME_TYPES = frozenset({
    "application/vnd.google-apps.document",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/pdf",
})

_FOLDER_MIME = "application/vnd.google-apps.folder"

_MIME_PRIORITY: dict[str, int] = {
    "application/vnd.google-apps.document": 1,   # Google Doc — highest priority
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": 2,  # DOCX
    "application/pdf": 3,                          # PDF — lowest priority
}

_FIELDS = "files(id,name,mimeType,modifiedTime,webViewLink),nextPageToken"

# Default retry — wraps all production Drive API calls
_RETRY = google_retry.Retry(
    predicate=google_retry.if_transient_error,
    deadline=300.0,
)


# ── Auth ──────────────────────────────────────────────────────────────────────

def build_service():
    """Build and return an authenticated Drive v3 service.

    Uses OAuth2 user credentials. On first run, opens a browser for consent
    and caches the token to TOKEN_PATH. Subsequent runs refresh silently.
    """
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
        with open(TOKEN_PATH, "w") as fh:
            fh.write(creds.to_json())
    return build("drive", "v3", credentials=creds)


# ── Internal helpers ──────────────────────────────────────────────────────────

def _mime_to_priority(mime: str) -> int:
    return _MIME_PRIORITY[mime]


def _list_files(
    service,
    folder_id: str,
    folder_path: str,
    retry,
) -> Generator[FileRecord, None, None]:
    """Recursively yield FileRecord for every supported-mime file under folder_id.

    Handles pagination (nextPageToken) and sub-folder recursion.
    All API calls are wrapped with the supplied retry object.
    """
    page_token = None
    while True:
        request = service.files().list(
            q=f"'{folder_id}' in parents and trashed=false",
            fields=_FIELDS,
            pageToken=page_token,
        )
        resp = retry(request.execute)()

        for item in resp.get("files", []):
            mime = item["mimeType"]
            if mime == _FOLDER_MIME:
                sub_name = item["name"]
                sub_path = f"{folder_path}/{sub_name}".lstrip("/") if folder_path else sub_name
                yield from _list_files(service, item["id"], sub_path, retry)
            elif mime in SUPPORTED_MIME_TYPES:
                yield FileRecord(
                    source_file_id=item["id"],
                    filename=item["name"],
                    mime_type=mime,
                    modified_time=item["modifiedTime"],
                    folder_path=folder_path or "/",
                    web_view_link=item.get("webViewLink", ""),
                    format_priority=_mime_to_priority(mime),
                    suppressed=0,
                )
            # All other mime types are silently skipped (AC 2)

        page_token = resp.get("nextPageToken")
        if not page_token:
            break


# ── Public API ────────────────────────────────────────────────────────────────

def sync_drive(service) -> list[FileRecord]:
    """Traverse the configured Drive folder tree and upsert all discovered files.

    Uses exponential backoff (deadline 300s) for transient API errors.
    Returns the full list of discovered FileRecords.
    """
    log.info("drive_sync.start", folder_id=settings.DRIVE_FOLDER_ID)
    records: list[FileRecord] = []
    for record in _list_files(service, settings.DRIVE_FOLDER_ID, "", _RETRY):
        store.upsert_file(record)
        records.append(record)
        log.debug(
            "drive_sync.file_discovered",
            source_file_id=record.source_file_id,
            filename=record.filename,
            mime_type=record.mime_type,
        )
    log.info("drive_sync.complete", total_files=len(records))
    return records


def download_binary(service, file_id: str, dest_path: Path) -> None:
    """Stream a binary file from Drive to dest_path with exponential backoff.

    Retries the full download on transient errors (deadline 300s).
    """
    def _fetch() -> bytes:
        request = service.files().get_media(fileId=file_id)
        fh = io.BytesIO()
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        return fh.getvalue()

    data = _RETRY(_fetch)()
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(data)


def export_google_doc(service, file_id: str) -> str:
    """Export a Google Doc as plain text with exponential backoff.

    Returns the decoded text content.
    """
    content = _RETRY(
        service.files().export(fileId=file_id, mimeType="text/plain").execute
    )()
    return content.decode("utf-8") if isinstance(content, bytes) else content
