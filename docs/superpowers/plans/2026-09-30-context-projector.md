# Context Projector V1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a FastAPI-only context projector that keeps complete SQLite history while sending Lucien one validated capsule plus a token-bounded raw tail.

**Architecture:** SQLite remains authoritative. FastAPI loads the conversation through the current user message, asks a pure projector for either the uncompressed view, a rotated capsule, a raw-history rebuild, or a safe fallback, then constructs the final model input and streams it. Node sends identifiers and one-turn inputs only; it never sees projection state or implements projection rules.

**Tech Stack:** Python 3 standard library, FastAPI/Pydantic, SQLite, existing Codex App Server adapter, Node.js 24 standard library tests

**Spec:** `docs/superpowers/specs/2026-09-30-context-projector-design.md`

## Global Constraints

- Context projection and final model-input construction live entirely inside FastAPI.
- Node forwards the request and streamed response; it gains no capsule, token-estimator, cut-point, summary, rebuild, or fallback logic.
- Original messages and attachment metadata stay complete in SQLite and are never deleted by compaction.
- V1 applies only to the existing FastAPI-backed Codex text route; other Node-hosted providers keep their current behavior.
- Use a 40,000 estimated-token rotation trigger, a 12,000-token raw tail, a capsule target near 1,500 tokens, and a 2,000-token hard capsule maximum.
- Rebuild from SQLite raw history after three successful incremental rotations; reject rebuild input above 200,000 estimated tokens.
- A capsule item has kind `active`, `open`, `decision`, or `correction`, the capsule has at most 12 items, and every item has at least one same-conversation user source at or before its coverage point.
- External Obsidian, Ombre Brain, Xinchao, and temporary-recall inputs are one-turn-only and never enter the summarizer or capsule evidence.
- Failure with a valid capsule may select its 12,000-token raw tail only from messages strictly after `covered_through_message_id`; covered history must not reappear verbatim.
- Add no runtime dependency, Node package, World Book, group chat, second AI, image-decay system, automatic tuning, TemporalGuard, ephemeral slot, or Tidal adapter.
- Do not install Dayflow or copy its AGPL-3.0 source.

## Review Focus

- A missing, malformed, or structurally stale `context_state` must degrade to raw authoritative history without crashing or mutating messages.
- A current message ID that is absent, belongs to another conversation, or is not a user message must be rejected before any summary or response-model call.
- One current user message larger than the nominal tail budget must remain whole and appear exactly once; it must not cause an empty rotation request.
- A syntactically valid capsule with duplicate, foreign, post-coverage, nonexistent, or assistant-only sources must be rejected as a whole while the old state remains unchanged.
- A timeout or invalid summary with an existing capsule must keep the capsule and select only uncovered raw IDs greater than its coverage point, including the current message exactly once.

---

### Task 1: Make SQLite expose authoritative projection inputs

**Files:**
- Modify: `server/storage.py:30-262`
- Modify: `server/test_storage.py:11-91`

**Interfaces:**
- Consumes: existing `ChatStorage.initialize()`, `save_message()`, and SQLite `messages` / `conversations` tables.
- Produces: `ChatStorage.load_projection_inputs(conversation_id: str, through_message_id: int) -> tuple[list[dict[str, object]], dict[str, object] | None]` and `ChatStorage.save_context_state(conversation_id: str, state: dict[str, object]) -> None`.

- [ ] **Step 1: Write failing storage migration and round-trip tests**

  Add `test_migrates_and_round_trips_context_state_without_changing_messages`. Assert an old database gains a nullable `context_state`, saving version-1 JSON returns the same object through `load_projection_inputs`, loading stops at the requested message ID, and every original message and attachment string is unchanged.

  ```python
  messages, state = storage.load_projection_inputs("main", current["id"])
  self.assertEqual([row["id"] for row in messages], [first["id"], current["id"]])
  self.assertEqual(state["covered_through_message_id"], first["id"])
  self.assertEqual(messages[0]["attachments"], original_attachments)
  ```

- [ ] **Step 2: Write failing invalid-input storage tests**

  Add `test_projection_load_rejects_wrong_current_message_and_ignores_bad_state`. Assert malformed JSON yields `state is None`; an absent or other-conversation `through_message_id` raises `LookupError`; and an assistant current message raises `ValueError`.

- [ ] **Step 3: Run the focused tests and confirm the new APIs are missing**

  Run: `.\.venv\Scripts\python.exe -m unittest server.test_storage -v`

  Expected: FAIL because `load_projection_inputs` and `save_context_state` do not exist.

- [ ] **Step 4: Implement the schema and storage methods**

  Add nullable `context_state TEXT` through the existing idempotent migration. `load_projection_inputs` must use one read transaction, return rows for exactly one conversation ordered by ID through the current user row, and parse only a JSON object; malformed or non-object JSON becomes `None`. `save_context_state` performs one `UPDATE` with compact UTF-8 JSON and raises `LookupError` if the conversation does not exist.

- [ ] **Step 5: Run storage tests**

  Run: `.\.venv\Scripts\python.exe -m unittest server.test_storage -v`

  Expected: all `server.test_storage` tests PASS.

- [ ] **Step 6: Commit the storage boundary**

  ```bash
  git add server/storage.py server/test_storage.py
  git commit -m "feat: store FastAPI context projection state"
  ```

### Task 2: Implement the pure capsule and token-tail projector

**Files:**
- Create: `server/context_projection.py`
- Create: `server/test_context_projection.py`

**Interfaces:**
- Consumes: message dictionaries returned by `ChatStorage.load_projection_inputs`; a summarizer callback with signature `Callable[[SummaryRequest], Awaitable[str]]` returning strict capsule JSON.
- Produces: `SummaryRequest(previous_capsule: dict[str, object] | None, messages: list[dict[str, object]], proposed_covered_through_message_id: int, rebuild: bool)`, `ProjectionResult(capsule: dict[str, object] | None, tail: list[dict[str, object]], state_to_persist: dict[str, object] | None, mode: Literal["plain", "incremental", "rebuild", "fallback"])`, `estimate_text_tokens(text: str) -> int`, and `project_context(messages: list[dict[str, object]], stored_state: dict[str, object] | None, summarize: Callable[[SummaryRequest], Awaitable[str]]) -> ProjectionResult`.

- [ ] **Step 1: Write failing estimator, below-trigger, and tail-boundary tests**

  Add tests that pin ASCII to `ceil(chars / 4)`, non-ASCII to one token per character, and eight fixed tokens per serialized message. Assert a working set below 40,000 returns `mode == "plain"` without calling the summarizer and combines a valid existing capsule with every raw message strictly after its coverage point. Assert rotation starts the roughly 12,000-token tail on a user message, keeps the current user message whole once, and preserves attachment metadata.

  ```python
  self.assertEqual(estimate_text_tokens("abcd你"), 2)
  self.assertEqual(result.tail[0]["role"], "user")
  self.assertEqual([row["id"] for row in result.tail].count(current_id), 1)
  ```

- [ ] **Step 2: Write failing incremental-rotation and capsule-validation tests**

  Assert a successful summary receives only the previous validated capsule plus uncovered raw messages before the new tail, writes version `1`, the known cut ID, the incremented `rotations_since_rebuild`, and an ISO-8601 UTC `updated_at`. Test the 12-item limit, allowed kinds, nonempty text, nonempty source IDs, same-conversation/existing/at-or-before-coverage sources, at least one user source per item, and the 2,000-token hard limit. Duplicate source IDs inside an item are invalid rather than silently normalized. Any stale stored-state field or single candidate violation rejects that capsule as a whole and returns the documented raw/fallback projection without `state_to_persist`.

- [ ] **Step 3: Write failing rebuild and oversized-rebuild tests**

  Set `rotations_since_rebuild` to `3`, then assert the next rotation has `rebuild is True`, `previous_capsule is None`, and messages begin at the first SQLite row. A successful rebuild resets the count to zero. Raw rebuild input above 200,000 estimated tokens must not call the summarizer and must return fallback with the prior state unchanged.

- [ ] **Step 4: Write failing fallback-isolation tests**

  For timeout, invalid JSON, empty output, and over-limit output, assert the stored state is not returned for persistence. With a valid capsule, assert every fallback tail ID is strictly greater than `covered_through_message_id`, its estimated target is 12,000, and the current user row appears exactly once. With no valid capsule, assert the newest raw target is 24,000. Add a single oversized-current-message case proving the message stays whole and no empty summarizer request is made.

  ```python
  self.assertTrue(all(row["id"] > covered_id for row in result.tail))
  self.assertEqual(result.tail[-1]["id"], current_id)
  self.assertIsNone(result.state_to_persist)
  ```

- [ ] **Step 5: Run the projector tests and confirm they fail**

  Run: `.\.venv\Scripts\python.exe -m unittest server.test_context_projection -v`

  Expected: FAIL because `server.context_projection` does not exist.

- [ ] **Step 6: Implement the minimal projector**

  Use only dataclasses, `json`, `math`, `datetime`, and typing from the standard library. Count ASCII runs as `ceil(run_length / 4)`, count each non-ASCII character as one, and add eight tokens per message. Select tails backward, extending to the preceding user boundary when the budget lands inside an exchange. Validate stored state before using its capsule. Catch only summary/parse/validation failures, log failure class and mode without capsule content, and produce the documented fallback; never edit message rows.

- [ ] **Step 7: Run projector and storage tests**

  Run: `.\.venv\Scripts\python.exe -m unittest server.test_context_projection server.test_storage -v`

  Expected: all focused tests PASS.

- [ ] **Step 8: Commit the projector**

  ```bash
  git add server/context_projection.py server/test_context_projection.py
  git commit -m "feat: add bounded FastAPI context projector"
  ```

### Task 3: Build summary and final model input inside FastAPI

**Files:**
- Modify: `server/codex_chat.py:1-87`
- Modify: `server/main.py:1-135`
- Modify: `server/test_codex_chat.py:1-55`
- Modify: `server/test_main.py:1-75`

**Interfaces:**
- Consumes: Task 1 storage methods; Task 2 `SummaryRequest`, `ProjectionResult`, and `project_context`; existing `stream_codex_app_server()` and `stream_chat_events()` transport.
- Produces: `summarize_context(request: SummaryRequest) -> str`, `build_model_input(projection: ProjectionResult, external_inputs: dict[str, str]) -> str`, and `prepare_chat_prompt(body: ChatRequest) -> str`. `ChatRequest` fields are `conversation_id: str`, `current_message_id: int`, `home_memory: str = ""`, `ob_memory: str = ""`, `shared_memory: str = ""`, and `request_context: str = ""`.

- [ ] **Step 1: Write failing summary-prompt and final-input tests**

  In `server/test_codex_chat.py`, assert `summarize_context` serializes message IDs, roles, text, and textual attachment receipts, asks for strict capsule JSON with the four allowed kinds, 12-item limit, 1,500-token target, and 2,000-token hard maximum. Assert rebuild input omits the previous capsule. Assert `build_model_input` orders capsule, labeled one-turn external blocks, then verbatim tail, and renders the current user message only from the tail.

- [ ] **Step 2: Write failing FastAPI orchestration tests**

  In `server/test_main.py`, patch storage and the model calls. Assert `prepare_chat_prompt` loads through the supplied user message ID, passes only SQLite messages and stored state to `project_context`, saves `state_to_persist` once before response streaming, and never places external values in `SummaryRequest`. Assert missing/wrong-conversation/non-user current IDs become HTTP 404/422 before summary or response invocation.

  ```python
  self.assertNotIn("OB secret", captured_summary_prompt)
  self.assertIn("OB secret", final_prompt)
  self.assertEqual(final_prompt.count("current user text"), 1)
  ```

- [ ] **Step 3: Write a failing integration fallback test**

  Use real `project_context` with fake storage and a summarizer that raises `TimeoutError`. Assert a preexisting capsule remains unsaved/unchanged, final raw message IDs are all greater than its coverage point, and `stream_chat_events` still receives a prompt ending in the current message. This is the integration proof for the newly added fallback boundary.

- [ ] **Step 4: Run focused FastAPI tests and confirm they fail**

  Run: `.\.venv\Scripts\python.exe -m unittest server.test_codex_chat server.test_main -v`

  Expected: FAIL because the structured request, summary turn, and input builder do not exist.

- [ ] **Step 5: Implement one reusable Codex text collector and the two input builders**

  Refactor only the existing App Server iteration needed by both calls: the summary path collects a complete ephemeral response string, while the response path keeps streaming chunks. The stable Lucien instructions remain the leading model-instruction layer through `model_instructions_file`; `build_model_input` adds only capsule, external one-turn blocks, and raw tail, so instructions are not duplicated. Do not pass external inputs to `summarize_context`.

- [ ] **Step 6: Implement FastAPI request orchestration**

  Replace the free-form `message` request with the six structured fields. `prepare_chat_prompt` catches Task 1 lookup/role errors as HTTP errors, invokes `project_context`, persists only a validated `state_to_persist`, then calls `build_model_input`. The route streams only ordinary chunk/done events; no capsule, coverage, cut, token, or rebuild data is returned.

- [ ] **Step 7: Run all Python tests**

  Run: `.\.venv\Scripts\python.exe -m unittest discover -s server -p 'test_*.py' -v`

  Expected: all Python tests PASS.

- [ ] **Step 8: Commit the FastAPI integration**

  ```bash
  git add server/codex_chat.py server/main.py server/test_codex_chat.py server/test_main.py
  git commit -m "feat: project Codex context inside FastAPI"
  ```

### Task 4: Reduce Node to a structured transport bridge and verify end to end

**Files:**
- Modify: `backend/server.mjs:277-324,683-694`
- Modify: `test/python-chat-bridge.test.mjs:1-37`
- Modify: `test/relay.test.mjs:10-138`
- Modify: `README.md:88-115`

**Interfaces:**
- Consumes: Task 3 `ChatRequest` wire shape and unchanged SSE chunk/done response format.
- Produces: `runFastApiCodex(payload: object, endpoint: string, timeoutMs?: number, fetchImpl?: typeof fetch) -> Promise<string>`; the FastAPI branch of `runCodex` forwards conversation/current-message identifiers and four one-turn strings without building a history prompt.

- [ ] **Step 1: Write failing structured-bridge tests**

  Change the bridge test to pass the exact six-field payload and assert the POST body is deeply equal to it. Add a relay-path assertion that the FastAPI Codex request uses `_context.conversationId`, `_context.currentMessageId`, `_context.homeMemory`, `_context.requestContext`, `obMemory`, and `sharedMemory`; it must not send Node's `history` array or the prebuilt `prompt`.

- [ ] **Step 2: Add a failing Node-boundary regression test**

  Read `backend/server.mjs` and assert it contains none of the projector schema/rule literals: `context_state`, `covered_through_message_id`, `rotations_since_rebuild`, `40000`, `12000`, `200000`, or a `capsule` request field. This permits ordinary provider/history code while preventing projector logic from drifting back into Node.

- [ ] **Step 3: Run focused Node tests and confirm they fail**

  Run: `node --test test/python-chat-bridge.test.mjs test/relay.test.mjs`

  Expected: FAIL because `runFastApiCodex` still accepts a prompt string and `runCodex` still sends a Node-built prompt.

- [ ] **Step 4: Implement the transport-only Node change**

  Make `runFastApiCodex` JSON-encode the supplied object unchanged. In the Python/no-current-attachment branch of `runCodex`, construct only the six transport fields and call it. Add `currentMessageId: messageId` and `requestContext: context` to the existing `_context` object at the relay call site. Leave every non-Python provider path and current attachment fallback unchanged; add no estimator, capsule parser, or projection condition.

- [ ] **Step 5: Update the README architecture and limits**

  Document that FastAPI owns projection and final input construction, SQLite retains all raw messages, the V1 budgets are 40K/12K/~1.5K/2K, rebuild follows three incremental rotations, and Node is transport-only for this route. Keep deferred image decay and non-FastAPI providers explicitly out of V1.

- [ ] **Step 6: Run all automated suites**

  Run: `npm test`

  Expected: all Node tests PASS.

  Run: `.\.venv\Scripts\python.exe -m unittest discover -s server -p 'test_*.py' -v`

  Expected: all Python tests PASS.

- [ ] **Step 7: Run one real FastAPI-backed chat smoke test**

  Start the existing relay/FastAPI stack, send one ordinary text message through the browser, and verify: the reply completes over SSE; the current user text appears once in the model input path; `conversations.context_state` is either unchanged below 40K or valid JSON after a forced test fixture rotation; and every row/attachment in `messages` remains present. Do not expose capsule content in browser responses or logs.

- [ ] **Step 8: Commit transport and documentation**

  ```bash
  git add backend/server.mjs test/python-chat-bridge.test.mjs test/relay.test.mjs README.md
  git commit -m "feat: forward projected chat requests to FastAPI"
  ```

### Task 5: Final specification audit

**Files:**
- Verify: `docs/superpowers/specs/2026-09-30-context-projector-design.md`
- Verify: all files changed in Tasks 1-4

**Interfaces:**
- Consumes: the four independently tested task deliverables.
- Produces: a clean branch whose implementation and tests cover every V1 verification item without deferred features.

- [ ] **Step 1: Audit the diff against every verification bullet in the spec**

  Run: `git diff HEAD~4 --check`

  Expected: no whitespace errors. Manually map spec lines 149-163 to named tests, including the strict fallback assertion `message.id > covered_through_message_id`.

- [ ] **Step 2: Confirm scope and dependency boundaries**

  Run: `git diff HEAD~4 -- package.json package-lock.json backend/server.mjs server`

  Expected: no dependency changes; no World Book, group chat, second AI, image decay, or non-FastAPI provider migration; no copied Dayflow source.

- [ ] **Step 3: Run the final test gate**

  Run: `npm test`

  Expected: PASS.

  Run: `.\.venv\Scripts\python.exe -m unittest discover -s server -p 'test_*.py' -v`

  Expected: PASS.

- [ ] **Step 4: Record final evidence without another code commit**

  Capture the two suite totals, the real smoke result, and `git status --short`. If any check fails, return to the owning task rather than adding a workaround in this audit task.
