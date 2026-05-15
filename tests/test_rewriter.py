"""Tests for rag_nord/query/rewriter.py — query rewriting with Ollama."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from structlog.testing import capture_logs

_HTTPX_PATCH = "rag_nord.query.rewriter.httpx.AsyncClient"

_HISTORY = [
    {"role": "user", "content": "Wer ist Gawan?"},
    {"role": "assistant", "content": "Gawan ist ein Shadowrunner."},
]


def _make_mock_client(response_text: str = "Gawans Bruder"):
    """Return a mock AsyncClient whose .post() returns a JSON mock response."""
    mock_client = AsyncMock()
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"response": response_text, "done": True}
    mock_resp.raise_for_status = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    return mock_client


class TestEmptyHistoryAndDisabled:
    @pytest.mark.asyncio
    async def test_empty_history_returns_original_no_ollama_call(self):
        mock_client = _make_mock_client()
        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            result = await rewrite("Und sein Bruder?", history=[])

        assert result == "Und sein Bruder?"
        mock_client.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_disabled_setting_returns_original_no_ollama_call(self, monkeypatch):
        monkeypatch.setattr("rag_nord.query.rewriter.settings.QUERY_REWRITE_ENABLED", False)
        mock_client = _make_mock_client()
        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            result = await rewrite("Und sein Bruder?", history=_HISTORY)

        assert result == "Und sein Bruder?"
        mock_client.post.assert_not_called()


class TestSuccessfulRewrite:
    @pytest.mark.asyncio
    async def test_nonempty_history_calls_ollama_and_returns_rewritten(self):
        mock_client = _make_mock_client("Gawans Bruder")
        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            result = await rewrite("Und sein Bruder?", history=_HISTORY)

        assert result == "Gawans Bruder"
        mock_client.post.assert_called_once()
        url = mock_client.post.call_args[0][0]
        assert "/api/generate" in url

    @pytest.mark.asyncio
    async def test_rewritten_query_is_stripped(self):
        mock_client = _make_mock_client("  Gawans Bruder\n")
        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            result = await rewrite("Und sein Bruder?", history=_HISTORY)

        assert result == "Gawans Bruder"

    @pytest.mark.asyncio
    async def test_history_trimmed_to_last_six_messages(self):
        """Prompt built from at most 6 tail messages to keep it short."""
        long_history = [
            {"role": "user", "content": f"Frage {i}"}
            for i in range(10)
        ]
        mock_client = _make_mock_client("rewritten")
        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            await rewrite("aktuelle Frage", history=long_history)

        prompt_sent = mock_client.post.call_args[1]["json"]["prompt"]
        # Only last 6 messages should appear — "Frage 4" through "Frage 9"
        assert "Frage 4" in prompt_sent
        assert "Frage 0" not in prompt_sent


class TestFallback:
    @pytest.mark.asyncio
    async def test_ollama_timeout_returns_original_with_warning(self):
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=httpx.TimeoutException("timeout"))
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            with capture_logs() as cap_logs:
                result = await rewrite("Und sein Bruder?", history=_HISTORY)

        assert result == "Und sein Bruder?"
        assert any(
            e.get("log_level") == "warning" and e.get("event") == "rewriter.fallback"
            for e in cap_logs
        )

    @pytest.mark.asyncio
    async def test_ollama_error_response_returns_original(self):
        mock_client = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock(
            side_effect=httpx.HTTPStatusError(
                "500", request=MagicMock(), response=MagicMock()
            )
        )
        mock_client.post = AsyncMock(return_value=mock_resp)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            with capture_logs() as cap_logs:
                result = await rewrite("Test?", history=_HISTORY)

        assert result == "Test?"
        # P7: must be warning level, not info
        assert any(
            e.get("event") == "rewriter.fallback" and e.get("log_level") == "warning"
            for e in cap_logs
        )

    @pytest.mark.asyncio
    async def test_ollama_empty_response_falls_back_to_original(self):
        """P4: Ollama returns {"response": ""} — must fall back, not pass empty to retrieve()."""
        mock_client = _make_mock_client(response_text="")
        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            result = await rewrite("Und sein Bruder?", history=_HISTORY)

        assert result == "Und sein Bruder?"

    @pytest.mark.asyncio
    async def test_ollama_missing_response_key_falls_back_to_original(self):
        """P5: Ollama returns {"error": "..."} with HTTP 200 — no "response" key."""
        mock_client = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"error": "model not found"}
        mock_resp.raise_for_status = MagicMock()  # HTTP 200, no exception
        mock_client.post = AsyncMock(return_value=mock_resp)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            result = await rewrite("Und sein Bruder?", history=_HISTORY)

        assert result == "Und sein Bruder?"

    @pytest.mark.asyncio
    async def test_brace_in_query_does_not_raise(self):
        """P1: query containing literal { } must not crash .format() with KeyError."""
        mock_client = _make_mock_client("rewritten")
        with patch(_HTTPX_PATCH, return_value=mock_client):
            from rag_nord.query.rewriter import rewrite
            # Should not raise, should call Ollama normally
            result = await rewrite("Was ist {history_text}?", history=_HISTORY)

        assert result == "rewritten"
