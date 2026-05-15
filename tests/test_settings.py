"""Tests for config/settings.py — Pydantic BaseSettings validation."""
import importlib
import sys

import pytest
from jinja2 import Environment
from pydantic import ValidationError


def _reload_settings(monkeypatch, extra_env=None):
    """Helper: set env vars, remove cached module, reload, return settings object."""
    # Ensure required vars are present unless overridden
    defaults = {
        "DRIVE_FOLDER_ID": "test-folder-id",
        "DRIVE_CREDENTIALS_FILE": "credentials.json",
    }
    if extra_env:
        defaults.update(extra_env)
    for key, val in defaults.items():
        if val is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, val)

    # Purge cached modules so reimport runs __init__ again
    for mod_name in list(sys.modules.keys()):
        if mod_name.startswith("config"):
            del sys.modules[mod_name]

    import config.settings as mod
    return mod.settings


class TestMissingRequiredVars:
    def test_missing_drive_folder_id_raises(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)  # no .env file → pydantic can't fall back to file
        monkeypatch.delenv("DRIVE_FOLDER_ID", raising=False)
        monkeypatch.setenv("DRIVE_CREDENTIALS_FILE", "credentials.json")
        for mod_name in list(sys.modules.keys()):
            if mod_name.startswith("config"):
                del sys.modules[mod_name]
        with pytest.raises((ValidationError, SystemExit)):
            import config.settings  # noqa: F401

    def test_missing_drive_credentials_file_raises(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)  # no .env file → pydantic can't fall back to file
        monkeypatch.setenv("DRIVE_FOLDER_ID", "test-folder-id")
        monkeypatch.delenv("DRIVE_CREDENTIALS_FILE", raising=False)
        for mod_name in list(sys.modules.keys()):
            if mod_name.startswith("config"):
                del sys.modules[mod_name]
        with pytest.raises((ValidationError, SystemExit)):
            import config.settings  # noqa: F401


class TestDefaults:
    def test_all_defaults_correct(self, monkeypatch):
        s = _reload_settings(monkeypatch)
        assert s.OLLAMA_MODEL == "gemma4:26b"
        assert s.OLLAMA_REQUEST_TIMEOUT == 60
        assert s.EMBEDDING_MODEL == "intfloat/multilingual-e5-large"
        assert s.RETRIEVAL_TOP_K == 10
        assert s.PROMPT_TEMPLATE_PATH == "config/prompts/default.jinja2"
        assert s.CHROMA_DISTANCE_FN == "cosine"
        assert s.CHROMA_COLLECTION_NAME == "rag_nord"
        assert s.TESSERACT_LANG == "deu"
        assert s.UI_PAGE_TITLE == "Rag Nord — LARP Wissenssuche"
        assert s.UI_CONTEXT_WINDOW_DEFAULT == 3

    def test_required_vars_set_correctly(self, monkeypatch):
        s = _reload_settings(monkeypatch)
        assert s.DRIVE_FOLDER_ID == "test-folder-id"
        assert s.DRIVE_CREDENTIALS_FILE == "credentials.json"

    def test_retrieval_top_k_is_int(self, monkeypatch):
        s = _reload_settings(monkeypatch)
        assert isinstance(s.RETRIEVAL_TOP_K, int)

    def test_ollama_timeout_is_int(self, monkeypatch):
        s = _reload_settings(monkeypatch)
        assert isinstance(s.OLLAMA_REQUEST_TIMEOUT, int)


class TestEnvOverrides:
    def test_ollama_model_override(self, monkeypatch):
        s = _reload_settings(monkeypatch, {"OLLAMA_MODEL": "llama3:8b"})
        assert s.OLLAMA_MODEL == "llama3:8b"

    def test_retrieval_top_k_override(self, monkeypatch):
        s = _reload_settings(monkeypatch, {"RETRIEVAL_TOP_K": "5"})
        assert s.RETRIEVAL_TOP_K == 5

    def test_collection_name_override(self, monkeypatch):
        s = _reload_settings(monkeypatch, {"CHROMA_COLLECTION_NAME": "my_corpus"})
        assert s.CHROMA_COLLECTION_NAME == "my_corpus"

    def test_context_window_default_override(self, monkeypatch):
        s = _reload_settings(monkeypatch, {"UI_CONTEXT_WINDOW_DEFAULT": "0"})
        assert s.UI_CONTEXT_WINDOW_DEFAULT == 0

    def test_context_window_default_too_large_raises(self, monkeypatch):
        with pytest.raises(ValidationError):
            _reload_settings(monkeypatch, {"UI_CONTEXT_WINDOW_DEFAULT": "11"})

    def test_context_window_default_negative_raises(self, monkeypatch):
        with pytest.raises(ValidationError):
            _reload_settings(monkeypatch, {"UI_CONTEXT_WINDOW_DEFAULT": "-1"})


class TestTesseractValidator:
    def test_invalid_tesseract_lang_raises(self, monkeypatch):
        """Setting a non-existent Tesseract language should raise ValueError."""
        s = _reload_settings(monkeypatch, {"TESSERACT_LANG": "zzz_nonexistent_lang"})
        with pytest.raises(ValueError):
            s.validate_tesseract_language()

    def test_deu_is_available(self, monkeypatch):
        """Default 'deu' language must be installed — requires: brew install tesseract-lang."""
        import pytesseract
        langs = pytesseract.get_languages(config="")
        assert "deu" in langs, (
            "Tesseract 'deu' language pack not installed. "
            "Run: brew install tesseract tesseract-lang"
        )


class TestPromptTemplate:
    TEMPLATE_PATH = "config/prompts/default.jinja2"

    def test_template_file_exists(self):
        import os
        assert os.path.isfile(self.TEMPLATE_PATH), f"Missing: {self.TEMPLATE_PATH}"

    def test_template_is_valid_jinja2(self):
        with open(self.TEMPLATE_PATH) as f:
            content = f.read()
        env = Environment()
        env.parse(content)  # raises TemplateSyntaxError if invalid

    def test_template_contains_german_instruction(self):
        with open(self.TEMPLATE_PATH) as f:
            content = f.read()
        assert "Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext." in content

    def test_template_contains_context_variable(self):
        with open(self.TEMPLATE_PATH) as f:
            content = f.read()
        assert "{{ context }}" in content

    def test_template_contains_query_variable(self):
        with open(self.TEMPLATE_PATH) as f:
            content = f.read()
        assert "{{ query }}" in content


class TestChatSystemPromptTemplate:
    TEMPLATE_PATH = "config/prompts/chat_system.jinja2"

    def test_template_file_exists(self):
        import os
        assert os.path.isfile(self.TEMPLATE_PATH), f"Missing: {self.TEMPLATE_PATH}"

    def test_template_is_valid_jinja2(self):
        with open(self.TEMPLATE_PATH) as f:
            content = f.read()
        env = Environment()
        env.parse(content)

    def test_template_contains_german_instruction(self):
        with open(self.TEMPLATE_PATH) as f:
            content = f.read()
        assert "Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext." in content

    def test_template_contains_context_variable(self):
        with open(self.TEMPLATE_PATH) as f:
            content = f.read()
        assert "{{ context }}" in content

    def test_template_does_not_contain_query_variable(self):
        """chat_system.jinja2 must NOT include {{ query }} — query is sent as user message."""
        with open(self.TEMPLATE_PATH) as f:
            content = f.read()
        assert "{{ query }}" not in content

    def test_chat_system_prompt_missing_raises_validation_error(self, monkeypatch, tmp_path):
        """ValidationError raised when CHAT_SYSTEM_PROMPT_PATH file does not exist."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("DRIVE_FOLDER_ID", "test-folder-id")
        monkeypatch.setenv("DRIVE_CREDENTIALS_FILE", "credentials.json")
        monkeypatch.setenv("CHAT_SYSTEM_PROMPT_PATH", str(tmp_path / "missing.jinja2"))
        for mod_name in list(sys.modules.keys()):
            if mod_name.startswith("config"):
                del sys.modules[mod_name]
        with pytest.raises((ValidationError, SystemExit)):
            import config.settings  # noqa: F401
