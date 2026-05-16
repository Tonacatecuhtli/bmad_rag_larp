# Story 6.2: API History Support & Chat Mode

Status: done

## Story

As a **developer**,
I want `POST /api/query` to accept an optional `history` array and `rag_nord/query/generator.py` to use Ollama's `/api/chat` endpoint when history is present,
so that the LLM can produce coherent follow-up answers that reference prior turns without hallucinating context it was never given.

## Acceptance Criteria

1. **Given** a `POST /api/query` request body `{"query": "...", "history": [{"role": "user", "content": "..."}, {"role": "assistant", "content": "..."}]}`,
   **When** the endpoint receives the request,
   **Then** `history` is parsed by Pydantic and passed through to `generator.generate()` alongside `query_text` and `result`; the field is optional and defaults to `[]`.

2. **Given** `generator.generate(query_text, result, history=[...])` is called with a non-empty history,
   **When** the Ollama request is assembled,
   **Then** the request goes to `/api/chat` (not `/api/generate`) with a `messages` array structured as: system message (chat_system template rendered with `{{ context }}`), followed by interleaved history turns, followed by `{"role": "user", "content": query_text}`.

3. **Given** `generator.generate(query_text, result, history=[])` is called with empty history (or no history),
   **When** the Ollama request is assembled,
   **Then** behaviour is identical to the current implementation — `/api/generate` with the existing `PROMPT_TEMPLATE_PATH` template; no regression.

4. **Given** a new `config/prompts/chat_system.jinja2` system prompt template,
   **When** loaded via a new `settings.CHAT_SYSTEM_PROMPT_PATH` (default: `config/prompts/chat_system.jinja2`),
   **Then** it renders with `{{ context }}` filled from retrieved chunks; the template instructs the LLM to answer in German and cite only from the provided context.

5. **Given** the Ollama `/api/chat` stream returns tokens,
   **When** they are processed,
   **Then** the existing SSE event schema is preserved unchanged — `{type: token}`, `{type: citation}`, `{type: done}`, `{type: error}`; UI receives the same events as before.

6. **Given** `tests/test_generator.py`,
   **When** run,
   **Then** new tests cover: history-absent path still uses `/api/generate`, history-present path uses `/api/chat` with correct messages structure, and the no-match fast path is unchanged.

7. **Given** `tests/test_api.py`,
   **When** run,
   **Then** existing tests still pass (no regressions), and new test confirms `history` field is accepted and forwarded to `generate()`.

## Tasks / Subtasks

- [x] Task 1: Add `CHAT_SYSTEM_PROMPT_PATH` to `config/settings.py` (AC: 4)
  - [x] Add `CHAT_SYSTEM_PROMPT_PATH: str = "config/prompts/chat_system.jinja2"` field
  - [x] Add `@field_validator("CHAT_SYSTEM_PROMPT_PATH")` with same file-existence check as `PROMPT_TEMPLATE_PATH`
  - [x] Add commented entry to `.env.example` under LLM section

- [x] Task 2: Create `config/prompts/chat_system.jinja2` (AC: 4)
  - [x] Render `{{ context }}` only (no `{{ query }}` — query goes in the user message)
  - [x] Instruct LLM to answer in German, cite only from corpus, use sentinel phrase for missing info

- [x] Task 3: Update `generator.py` to support `/api/chat` path (AC: 2, 3, 5)
  - [x] Add `history: list[dict] | None = None` param to `generate()` signature; normalize to `[]` inside
  - [x] Add `_chat_template_cache: jinja2.Template | None = None` module-level var
  - [x] Add `_get_chat_template() -> jinja2.Template` function (same pattern as `_get_template()`, uses `settings.CHAT_SYSTEM_PROMPT_PATH`)
  - [x] Branch inside `generate()`: if `history` (truthy) → build `/api/chat` messages array and call `/api/chat`; else → existing `/api/generate` path unchanged
  - [x] For `/api/chat` token extraction: `data.get("message", {}).get("content", "")` (not `data.get("response", "")`)
  - [x] Preserve all existing logic: `done_received`, `_NO_ANSWER_SENTINEL` check, citation emission, error handling, timeout

- [x] Task 4: Update `rag_nord/api/app.py` — add `history` to `QueryRequest` (AC: 1)
  - [x] Add `history: list[dict] = Field(default_factory=list)` to `QueryRequest`
  - [x] Change `generate(body.query_text, result)` call to `generate(body.query_text, result, history=body.history)`

- [x] Task 5: Update `tests/test_api.py` — fix fake generators + add history test (AC: 7)
  - [x] Add `history=None` param to `_fake_generate_happy(query, result, history=None)` (MUST do — app.py now calls with `history=` kwarg; existing tests fail with TypeError otherwise)
  - [x] Add `history=None` param to `_fake_generate_no_match(query, result, history=None)`
  - [x] Scan all inline `_*_generate` functions inside test methods and add `history=None` to each
  - [x] Add `test_history_field_forwarded_to_generate()` — verify history list passed in body is forwarded to generate()

- [x] Task 6: Add tests to `tests/test_generator.py` (AC: 6)
  - [x] Add `OLLAMA_CHAT_LINES` fixture with `/api/chat`-format tokens: `{"message": {"content": "Die", "role": "assistant"}, "done": false}`
  - [x] `test_history_absent_uses_generate_endpoint` — capture URL, assert `/api/generate` called
  - [x] `test_history_present_uses_chat_endpoint` — capture URL, assert `/api/chat` called
  - [x] `test_history_present_messages_structure` — assert messages = [system, *history, user_query]
  - [x] `test_history_present_system_message_contains_context` — assert system msg content has context
  - [x] `test_history_present_token_extraction_uses_message_content` — assert token events work with chat format
  - [x] `test_history_empty_list_uses_generate_endpoint` — `history=[]` stays on `/api/generate`
  - [x] `test_no_match_fast_path_unaffected_by_history` — no_match=True, history=[...], no Ollama call

### Review Findings

- [x] [Review][Patch] Unvalidated `history` roles allow prompt injection + malformed-key DoS [`rag_nord/api/app.py:122`] — `history: list[dict]` accepts arbitrary roles including `"system"`, enabling prompt injection between the grounded system message and user turn. Also: items with missing `role`/`content` keys pass Pydantic and cause Ollama HTTP 400. Fix: add `HistoryMessage(BaseModel)` with `role: Literal["user", "assistant"]` and `content: str`; change field to `list[HistoryMessage]`; serialize with `[m.model_dump() for m in body.history]` before passing to `generate()`.
- [x] [Review][Patch] `data.get("message", {})` fails when Ollama sends `{"message": null, "done": true}` [`rag_nord/query/generator.py:~180`] — `.get(key, default)` only uses the default when the key is absent; an explicit `null` value returns `None`, causing `AttributeError: 'NoneType' has no attribute 'get'`. Fix: `(data.get("message") or {}).get("content", "")`.
- [x] [Review][Patch] `test_history_present_messages_structure` missing `len(messages)` assertion [`tests/test_generator.py`] — index-based checks pass even if spurious messages are inserted. Fix: add `assert len(messages) == len(_HISTORY) + 2`.
- [x] [Review][Defer] Jinja2 `autoescape=False` SSTI via corpus content [`rag_nord/query/generator.py`] — deferred, pre-existing: `_get_template()` uses same pattern; not introduced by this story.
- [x] [Review][Defer] Context window overflow silently truncates RAG system message first [`rag_nord/query/generator.py:153`] — deferred, out of scope; context slider (Stories 6-4/6-5) is the intended mitigation.

## Dev Notes

### Critical: Two Ollama Response Formats

The token extraction logic MUST differ between the two paths:

```python
# /api/generate response line:
{"response": "Die", "done": false}
token = data.get("response", "")          # ← existing code

# /api/chat response line:
{"message": {"content": "Die", "role": "assistant"}, "done": false}
token = data.get("message", {}).get("content", "")   # ← new chat path
```

The `done` field is the same in both formats: `data.get("done")` works unchanged.

### /api/chat Messages Array Structure

```python
messages = [
    {"role": "system", "content": _get_chat_template().render(context=context_str)},
    # interleaved history turns (already structured as {"role": "user/assistant", "content": "..."})
    *history,
    # current user query
    {"role": "user", "content": query_text},
]
```

The history turns come from `store.get_conversation_messages()` (in story 6-4/6-5), but for this story the API just passes through whatever the client sends. No transformation needed.

### Template Cache Pattern (copy exactly from existing code)

```python
# Existing (do not change):
_template_cache: jinja2.Template | None = None

def _get_template() -> jinja2.Template:
    global _template_cache
    if _template_cache is None:
        path = Path(settings.PROMPT_TEMPLATE_PATH)
        env = jinja2.Environment(...)
        _template_cache = env.get_template(path.name)
    return _template_cache

# New (same pattern):
_chat_template_cache: jinja2.Template | None = None

def _get_chat_template() -> jinja2.Template:
    global _chat_template_cache
    if _chat_template_cache is None:
        path = Path(settings.CHAT_SYSTEM_PROMPT_PATH)
        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(path.parent)),
            autoescape=False,
        )
        _chat_template_cache = env.get_template(path.name)
    return _chat_template_cache
```

### AC3 Regression: history=[] MUST Use /api/generate

When `history` is empty (falsy), the code MUST follow the exact existing `/api/generate` path — same URL, same prompt assembly, same token extraction via `data.get("response", "")`. This is a hard non-regression requirement. Do not change the else branch at all.

```python
if history:
    # /api/chat path (new)
    ...
else:
    # existing /api/generate path — DO NOT MODIFY this branch
    prompt = _get_template().render(context=context_str, query=query_text)
    ...
```

### Critical: test_api.py Fake Generator Signatures MUST Be Updated

`app.py` currently calls `generate(body.query_text, result)`. After this story it calls `generate(body.query_text, result, history=body.history)`. Any fake/stub function used as `side_effect` for `generate` in tests MUST accept the `history` kwarg, or existing tests will fail with `TypeError: got an unexpected keyword argument 'history'`.

**All locations to update in test_api.py:**
- Module-level: `_fake_generate_happy(query, result)` → `_fake_generate_happy(query, result, history=None)`
- Module-level: `_fake_generate_no_match(query, result)` → `_fake_generate_no_match(query, result, history=None)`
- Inline `_slow_generate(query, result)` inside `test_disconnect_stops_stream` → add `history=None`
- Inline `_failing_generate(query, result)` inside `test_query_generate_error_yields_sse_error` → add `history=None`
- Any other inline generators in test_api.py — search for `async def _.*generate` and update all

### test_generator.py: Capturing the Ollama URL in Tests

To assert which endpoint was called, use the `_capture_stream` pattern already established in `test_prompt_contains_query_and_context` (line ~301):

```python
def _capture_stream(method, url, json, **kwargs):
    captured["url"] = url
    captured["messages"] = json.get("messages", [])
    return mock_response

mock_client.stream = MagicMock(side_effect=_capture_stream)
```

### OLLAMA_CHAT_LINES for Chat Tests

```python
OLLAMA_CHAT_LINES = [
    '{"message": {"role": "assistant", "content": "Die"}, "done": false}',
    '{"message": {"role": "assistant", "content": " Inquisition"}, "done": false}',
    '{"message": {"role": "assistant", "content": ""}, "done": true}',
]
```
Use `_make_stream_mock(OLLAMA_CHAT_LINES)` for chat-path tests.

### chat_system.jinja2 Content

Follow the existing `default.jinja2` style. Content should be:
```
Du bist ein Bibliothekar und Experte für das LARP-Regelwerk von Rag Nord. Beantworte die Frage ausschließlich auf Basis der folgenden Quellen aus dem Korpus.
Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext.
Wenn die Antwort nicht im Kontext enthalten ist, antworte: "Diese Information ist im Korpus nicht vorhanden."

Kontext:
{{ context }}
```
**No `{{ query }}` variable** — the current question is sent as a user message in the conversation array.

### settings.py: Field Validator Pattern

Copy the existing `validate_prompt_template_exists` pattern exactly:

```python
@field_validator("CHAT_SYSTEM_PROMPT_PATH")
@classmethod
def validate_chat_system_prompt_exists(cls, v: str) -> str:
    if not Path(v).exists():
        raise ValueError(
            f"Chat system prompt template not found: '{v}'. "
            "Ensure the file exists at the path relative to the project root."
        )
    return v
```

### What Must Be Preserved in generator.py

Everything in the `else` branch (history-absent path) stays EXACTLY as it is today:
- `_format_context()` unchanged
- `_get_template()` unchanged
- `_build_citations()` unchanged
- `_NO_ANSWER_SENTINEL` check unchanged
- `done_received` flag unchanged
- All exception handlers (TimeoutException, generic Exception) unchanged
- SSE event schema unchanged (both paths produce the same event types)

### QueryRequest: list[dict] Type

Use `list[dict]` for simplicity — the history is pass-through from client to generator. Pydantic will validate that it's a list and each element is a dict.

```python
history: list[dict] = Field(default_factory=list)
```

Do NOT use `list[dict[str, str]]` — Pydantic v2 serialization of that type can be finicky, and the actual values may include non-string nested values in future stories.

### Project Structure Notes

- Modify only: `config/settings.py`, `rag_nord/query/generator.py`, `rag_nord/api/app.py`, `tests/test_generator.py`, `tests/test_api.py`, `.env.example`
- Create only: `config/prompts/chat_system.jinja2`
- No new pip dependencies required (jinja2, httpx, pydantic already in use)

### References

- [Source: rag_nord/query/generator.py] — existing `/api/generate` call at lines ~125-146; token extraction at line 140; `_get_template()` cache pattern lines ~38-47; `_format_context()`, `_build_citations()`, error handlers
- [Source: rag_nord/api/app.py] — `QueryRequest` model at lines ~116-121; `generate()` call at line 166
- [Source: config/settings.py] — `PROMPT_TEMPLATE_PATH` + validator pattern at lines ~42-66
- [Source: tests/test_generator.py] — `_make_stream_mock()` at lines ~33-52; `OLLAMA_LINES` format; `_capture_stream` pattern at lines ~301-305; `_HTTPX_PATCH` constant
- [Source: tests/test_api.py] — `_fake_generate_happy(query, result)` at line 26; all fake generators that need `history=None` param; `client` fixture; `_collect_sse_events()` helper
- [Source: _bmad-output/planning-artifacts/epics.md#Story 6-2] — acceptance criteria source
- [Source: _bmad-output/implementation-artifacts/6-1-sqlite-conversation-store.md] — previous story patterns; atomicity fix patterns

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6

### Debug Log References

None — all tests passed on first attempt.

### Completion Notes List

- Task 1: Added `CHAT_SYSTEM_PROMPT_PATH` field + `validate_chat_system_prompt_exists` validator to `config/settings.py` (mirrors `PROMPT_TEMPLATE_PATH` pattern). Added commented entry to `.env.example`.
- Task 2: Created `config/prompts/chat_system.jinja2` — German instruction with `{{ context }}` only (no `{{ query }}`).
- Task 3: Extended `generator.py` — added `_chat_template_cache`, `_get_chat_template()`, and `history` param to `generate()`. When history is truthy: uses `/api/chat` with messages array [system, *history, user_query] and extracts tokens via `data["message"]["content"]`. When history is empty/None: uses `/api/generate` path unchanged (AC3 non-regression).
- Task 4: Added `history: list[dict] = Field(default_factory=list)` to `QueryRequest` in `app.py`; `generate()` call updated to pass `history=body.history`.
- Task 5: Updated all 4 fake generator signatures in `test_api.py` to accept `history=None`. Added `test_history_field_forwarded_to_generate` and `test_history_field_defaults_to_empty_list`.
- Task 6: Added `OLLAMA_CHAT_LINES` constant and 8 new tests in `test_generator.py` covering both Ollama endpoint paths, messages structure, system content, token extraction, and no-match fast path.
- Also added `TestChatSystemPromptTemplate` class (6 tests) to `test_settings.py`.
- Pre-existing failure: `test_settings.py::TestDefaults::test_all_defaults_correct` — local `.env` overrides `OLLAMA_REQUEST_TIMEOUT` and `UI_PAGE_TITLE`. Not introduced by this story.
- Final count: 409 passed, 1 pre-existing failure (unchanged baseline).

### File List

- `config/settings.py` (modify)
- `config/prompts/chat_system.jinja2` (create)
- `rag_nord/query/generator.py` (modify)
- `rag_nord/api/app.py` (modify)
- `tests/test_generator.py` (modify)
- `tests/test_api.py` (modify)
- `tests/test_settings.py` (modify)
- `.env.example` (modify)
