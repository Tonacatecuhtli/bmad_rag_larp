"""Single config source for the entire project.

All modules must import config via:
    from config.settings import settings

Never use os.environ.get() directly anywhere else in the codebase.
"""
import logging
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
    )

    # ── Required (no default — must be set in .env) ───────────────────────────
    DRIVE_FOLDER_ID: str
    DRIVE_CREDENTIALS_FILE: str

    # ── LLM (Ollama) ─────────────────────────────────────────────────────────
    OLLAMA_MODEL: str = "gemma4:26b"
    # gemma4:26b cold start can take 30–90s; default httpx timeout is 5s — must override
    OLLAMA_REQUEST_TIMEOUT: int = 60
    OLLAMA_BASE_URL: str = "http://localhost:11434"

    # ── Embeddings ───────────────────────────────────────────────────────────
    EMBEDDING_MODEL: str = "intfloat/multilingual-e5-large"

    # ── Retrieval ────────────────────────────────────────────────────────────
    RETRIEVAL_TOP_K: int = Field(default=10, gt=0)
    # Cosine distance cutoff: 0.0 = identical, 2.0 = opposite. Results beyond
    # this threshold are treated as irrelevant and the fallback path is tried instead.
    RETRIEVAL_DISTANCE_THRESHOLD: float = Field(default=0.5, ge=0.0, le=2.0)
    QUERY_MAX_LEN: int = Field(default=2000, gt=0)
    EMBEDDING_MAX_TOKENS: int = Field(default=512, gt=0)
    QUERY_REWRITE_ENABLED: bool = True
    PROMPT_TEMPLATE_PATH: str = "config/prompts/default.jinja2"
    CHAT_SYSTEM_PROMPT_PATH: str = "config/prompts/chat_system.jinja2"

    # ── Vector Store ─────────────────────────────────────────────────────────
    # Must be cosine — L2 on normalized e5-large vectors produces wrong ranking silently
    CHROMA_DISTANCE_FN: Literal["cosine", "l2", "ip"] = "cosine"
    CHROMA_COLLECTION_NAME: str = "rag_nord"

    # ── OCR ──────────────────────────────────────────────────────────────────
    TESSERACT_LANG: str = "deu"

    # ── Web UI ───────────────────────────────────────────────────────────────
    UI_PAGE_TITLE: str = "Rag Nord — LARP Wissenssuche"
    UI_CONTEXT_WINDOW_DEFAULT: int = Field(default=3, ge=0, le=10)

    # ── Logging ──────────────────────────────────────────────────────────────
    LOG_LEVEL: str = "INFO"

    @field_validator("PROMPT_TEMPLATE_PATH")
    @classmethod
    def validate_prompt_template_exists(cls, v: str) -> str:
        if not Path(v).exists():
            raise ValueError(
                f"Prompt template not found: '{v}'. "
                "Ensure the file exists at the path relative to the project root."
            )
        return v

    @field_validator("CHAT_SYSTEM_PROMPT_PATH")
    @classmethod
    def validate_chat_system_prompt_exists(cls, v: str) -> str:
        if not Path(v).exists():
            raise ValueError(
                f"Chat system prompt template not found: '{v}'. "
                "Ensure the file exists at the path relative to the project root."
            )
        return v

    def validate_tesseract_language(self) -> None:
        """Verify the configured Tesseract language pack is installed.

        Called explicitly at API/ingestion startup — not at import time — so that
        processes that don't use OCR (e.g. the web UI) can import settings safely.

        Tesseract silently falls back to English if the language pack is missing,
        producing garbage OCR output with no error. Fail fast at startup instead.
        Supports multi-language syntax (e.g. 'deu+eng') — each code is checked individually.
        """
        import pytesseract
        from pytesseract import TesseractNotFoundError

        try:
            available = pytesseract.get_languages(config="")
        except TesseractNotFoundError:
            raise ValueError(
                "Tesseract OCR binary not found. "
                "Run: brew install tesseract tesseract-lang"
            )
        except Exception as e:
            raise ValueError(f"Tesseract language check failed: {e}") from e

        for lang in self.TESSERACT_LANG.split("+"):
            if lang not in available:
                raise ValueError(
                    f"Tesseract language '{lang}' is not installed. "
                    f"Run: brew install tesseract tesseract-lang\n"
                    f"Available languages: {available}"
                )


settings = Settings()
