# Context Projector V1 Design

> **历史记录（已停止作为现行开发指令使用）。** 本文保存当时的设计与验证背景，其中旧电脑环境、端口、架构、分支、测试命令和任务步骤不代表当前状态，不要据此重新实施或部署。现行开发和运行环境以 [Android Termux 部署说明](../../reading-mcp-android.md) 及当前代码为准。

Date: 2026-09-30

## Goal

Build a small, reliable conversation projection layer for the one-to-one Sienna and Lucien chat. SQLite remains the complete source of truth. For each FastAPI-backed model turn, the model receives one bounded state capsule plus a token-bounded verbatim tail instead of an ever-growing transcript.

This design borrows concepts from Dayflow without installing its Node package or copying its AGPL-3.0 source. The relevant ideas are a caller-owned raw archive, a replaceable capsule, an absolute token budget, a verbatim tail, periodic rebuilding from raw history, and a strict boundary around external recall.

## Hard boundaries

- Context projection and final model-input construction live entirely inside FastAPI.
- Node forwards the request and streamed response. It never receives, consumes, or reconstructs a projection result.
- Node gains no token estimator, capsule schema, cut-point rule, summary prompt, rebuild rule, or fallback rule.
- Original messages and attachment metadata remain complete in SQLite and are never deleted by compaction.
- Obsidian, Ombre Brain, Xinchao, and temporary recall keep their existing responsibilities and remain separate from the projector.
- No World Book, group chat, second AI, Dayflow package, Node dependency, automatic tuning, TemporalGuard, ephemeral slots, or Tidal adapter is added.
- Image decay is not part of V1. It may be added only after capsule, token tail, rebuild, and fallback are stable.

## V1 scope

V1 is integrated only into the existing FastAPI-backed Codex text-chat path. Model providers that still execute inside Node keep their current behavior during this phase. They do not receive the capsule and Node does not emulate projection for them. Moving those provider invocations behind FastAPI is a separate migration.

## Data ownership

The `messages` table remains authoritative. A new `context_state` JSON column on `conversations` stores one replaceable projection state:

```json
{
  "version": 1,
  "capsule": {
    "items": [
      {
        "kind": "active",
        "text": "Current state required to continue the conversation",
        "source_message_ids": [42]
      }
    ],
    "bridge": "Short unfinished transition into the live tail"
  },
  "covered_through_message_id": 120,
  "rotations_since_rebuild": 2,
  "updated_at": "2026-09-30T10:00:00Z"
}
```

Allowed item kinds are `active`, `open`, `decision`, and `correction`. These describe short-lived working state, not durable personal memory. The capsule contains at most 12 items.

Each capsule item's `source_message_ids` must contain only IDs that:

1. refer to an existing message;
2. belong to the same conversation;
3. be at or before the proposed `covered_through_message_id`;

In addition, every capsule item must include at least one user-authored source message.

The validator rejects the entire candidate capsule if any item violates these rules. Assistant-only claims cannot become capsule state. Xinchao, OB, Obsidian, and temporary recall blocks are not stored as chat messages and are never supplied to the summarizer, so they cannot serve as capsule sources. If the user confirms a recalled fact in a new user message, that user message may become valid evidence later.

## Token policy

V1 uses fixed absolute budgets:

- rotation trigger: 40,000 estimated tokens in the compressible conversation working set;
- verbatim tail: approximately 12,000 estimated tokens;
- capsule target: approximately 1,500 estimated tokens;
- capsule hard maximum: 2,000 estimated tokens.

The compressible working set consists only of the current capsule and raw conversation messages after `covered_through_message_id`. Stable prompts and one-turn external injections do not cause rotation because compaction cannot shrink them.

The estimator uses no new dependency. It conservatively counts ASCII at roughly four characters per token, non-ASCII at one character per token, plus a small fixed cost per message. This estimate chooses boundaries; it is not used for billing.

Tail selection walks backward from the current user message until the 12,000-token target is reached, then moves the cut to a user-message boundary. It never splits a user/assistant exchange, and it always retains the current user message verbatim.

## Projection flow

For a FastAPI-backed reply:

1. Node forwards the conversation ID, current message ID, current request metadata, and one-turn external inputs to FastAPI.
2. FastAPI loads authoritative messages and `context_state` from SQLite.
3. The Context Projector validates the stored state and estimates the compressible working set.
4. Below 40,000 tokens, it returns the existing capsule plus all uncovered raw messages.
5. At or above 40,000 tokens, it selects a 12,000-token verbatim tail and attempts rotation.
6. FastAPI validates and persists a successful capsule update atomically.
7. The FastAPI input builder combines, in order: stable Lucien instructions, the capsule, one-turn external inputs, and the verbatim tail. The tail ends with the current user message and carries its current attachments.
8. FastAPI invokes the model and streams the reply to Node. Projection internals are not returned to Node.

The current user message already exists in SQLite before projection. The builder addresses it by message ID and includes it exactly once as the last tail message.

## Incremental rotation

Normal rotation summarizes:

```text
previous validated capsule
+ raw messages after the previous coverage point and before the new tail
-> one replacement capsule
```

The summarizer uses a separate ephemeral FastAPI-side model turn with strict JSON output. The old capsule is input state, not appended prose. A successful candidate replaces the previous capsule and advances `covered_through_message_id` to the last raw message summarized.

The summary prompt asks only for state required to avoid a concrete next-turn error. It excludes completed chatter, searchable knowledge, stale plans, and durable personal memory that belongs in the existing memory systems.

## Raw-history rebuild

After three successful incremental rotations, the next rotation rebuilds the capsule from SQLite raw messages from the beginning of the conversation through the new cut point. The previous capsule is not included in the rebuild request.

A successful rebuild resets `rotations_since_rebuild` to zero. A failed rebuild keeps the current capsule, coverage point, and rotation count unchanged. This prevents an invalid rebuild from destroying a healthy state and prevents indefinite summary-on-summary drift.

If the complete raw rebuild input exceeds 200,000 estimated tokens, V1 treats the rebuild as failed rather than sending an unsafe oversized request. It keeps the validated capsule and uses the normal fallback. Supporting larger rebuilds would require a separately designed raw-evidence reduction pass and is outside V1.

V1 does not add a time-based rebuild trigger. Rotation count is sufficient for the first version and is easier to verify.

## Failure fallback

Compression must never block a chat reply or corrupt state.

- Invalid JSON, timeout, model failure, invalid source IDs, an empty result, or a capsule over 2,000 estimated tokens causes the candidate to be discarded.
- Existing capsule state and `covered_through_message_id` remain unchanged.
- If a valid capsule already exists, the current turn uses that capsule plus the newest 12,000 tokens selected only from raw messages after `covered_through_message_id`. Messages already represented by the capsule must never re-enter the model input verbatim during fallback.
- If no capsule exists yet, the current turn uses the newest 24,000 tokens of raw messages.
- The original SQLite history remains available for the next retry.
- Failures are logged server-side without exposing private capsule contents.

## External memory boundary

FastAPI builds the capsule and tail before adding external context. Obsidian continuity, OB recall, Xinchao state, and temporary recall are one-turn inputs. They are visible to the final response model but absent from summarizer input.

Assistant replies influenced by external memory remain in raw history, but capsule items still require at least one user-authored source message. This prevents an assistant echo from silently turning recalled material into durable working state.

## Attachments in V1

V1 preserves attachment metadata in raw SQLite messages and keeps current attachment handling unchanged. The projector may render a small textual receipt such as `[attachment sent: name]` when serializing history for the summarizer, but it does not implement image re-send or decay policy yet.

Image decay becomes eligible only after the core projector passes production validation. Its future design must remain FastAPI-only.

## Components

- `server/context_projection.py`: token estimation, tail cutting, capsule parsing and validation, rotation decisions, rebuild decisions, and fallback projection.
- `server/storage.py`: schema migration and atomic load/save of `context_state`; authoritative message queries remain here.
- `server/main.py`: structured FastAPI chat request and internal orchestration.
- `server/codex_chat.py`: FastAPI-side final input construction, summary turn, and response-model invocation.
- `backend/server.mjs`: transport wiring only. No projection data or rules.

No additional runtime dependency is required.

## Verification

Automated checks must prove:

- history below 40,000 tokens is not rotated;
- history above 40,000 tokens produces a capsule plus a roughly 12,000-token verbatim tail;
- cuts occur at user-message boundaries and the current message appears once;
- capsule output targets 1,500 tokens and rejects anything over 2,000;
- every source ID exists in the same conversation and each item has user evidence;
- external injected blocks never enter summarizer input;
- the third completed incremental cycle causes the next rotation to rebuild from SQLite raw history without the old capsule;
- summary failure leaves stored state unchanged and selects the documented fallback tail;
- failure fallback never selects raw messages at or before `covered_through_message_id`;
- all raw messages and attachment metadata remain unchanged;
- the Node bridge contains no capsule, token, cut, summary, or rebuild logic;
- existing Node and Python suites remain green;
- a real FastAPI-backed chat turn still streams a complete response after projection is enabled.

## Deferred work

- old-image decay and image-discussion heuristics;
- measured provider-token feedback;
- automatic profile tuning;
- time-based rebuilds;
- raw-history rebuilds beyond the 200,000-token V1 safety ceiling;
- projector support for providers still executed in Node;
- fresh-conversation recommendations and other Dayflow lifecycle features.

These are deferred because none is required to make the capsule, token tail, raw rebuild, and fallback loop correct.

## Reference boundary

Design concepts were reviewed from Dayflow at commit `30b338c716e3025a175c2d9214a0959ec8165a77`, especially its README, architecture document, projection flow, fixed profiles, lifecycle validation, media decay, and tests. No Dayflow source is vendored, installed, or copied into this project.

- [Dayflow README](https://github.com/lucien567/dayflow/blob/30b338c716e3025a175c2d9214a0959ec8165a77/README.md)
- [Dayflow architecture](https://github.com/lucien567/dayflow/blob/30b338c716e3025a175c2d9214a0959ec8165a77/docs/architecture.md)
- [Dayflow projection source](https://github.com/lucien567/dayflow/blob/30b338c716e3025a175c2d9214a0959ec8165a77/src/dayflow.js)
