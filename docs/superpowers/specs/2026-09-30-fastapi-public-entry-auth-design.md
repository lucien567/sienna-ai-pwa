# FastAPI Public Entry and Authentication Design

> **历史记录（已停止作为现行开发指令使用）。** 本文保存当时的设计与验证背景，其中旧电脑环境、端口、架构、分支、测试命令和任务步骤不代表当前状态，不要据此重新实施或部署。现行开发和运行环境以 [Android Termux 部署说明](../../reading-mcp-android.md) 及当前代码为准。

Date: 2026-09-30

## Goal

Make FastAPI the only public HTTP entry for Sienna × Lucien Home while preserving the current browser contract, Relay key login, PWA URL, SQLite data, and one-to-one chat behavior. Node becomes a loopback-only executor service for provider calls, provider credential configuration, and Web Push. The old Node public router and its HMAC/Cookie authentication implementation are deleted after the new path passes automated and real end-to-end validation.

## Approved boundaries

- FastAPI owns the public listener, authentication, authorization, CSRF check, static PWA delivery, `/relay/*` API, SSE, chat, conversations, history, attachments, and all chat-side decisions.
- Node listens only on loopback and accepts only requests carrying the per-launch internal secret.
- Node may execute an explicitly named provider job, manage provider executor configuration, persist Web Push subscriptions, and execute Web Push. It does not select providers, order replies, inject memory, store chat messages, publish SSE, authenticate browser users, or serve the PWA.
- The public browser paths remain unchanged. The frontend continues to use `/relay/app/*`, `/relay/uploads/*`, `/sw.js`, and the existing static asset paths.
- The public service remains on port `8787`. This preserves the existing local URL and avoids a Tailscale forwarding change.
- The Node internal service moves to `127.0.0.1:8092` by default and is never bound to a public interface.
- No new runtime dependency is added.
- Group chat, a second AI, image-decay policy, new memory behavior, and provider rewrites are outside this slice.
- The disabled `Sienna AI Relay` scheduled task is not enabled or otherwise changed by this code migration.
- No GitHub push is part of this slice.

## Alternatives considered

### Keep Node as an unauthenticated public reverse proxy

Rejected. It would leave Node in the public request path, preserve duplicate routing code, and fail the goal of moving the public entry to FastAPI.

### Rewrite provider executors and Web Push in Python now

Rejected for this slice. It would enlarge a security-sensitive migration with unrelated provider and Push rewrites. The loopback executor boundary lets the public/authentication move complete without duplicating those implementations.

### Selected: preserve the public port and move Node behind FastAPI

FastAPI takes port `8787`; Node moves to internal port `8092`. Existing browser and Tailscale paths stay stable. This is the smallest complete replacement that allows the Node browser authentication code and all Node public routes to be deleted.

## Runtime topology

```text
Browser / PWA / Tailscale Funnel
  -> FastAPI 127.0.0.1:8787
       -> SQLite chat data and attachment files
       -> FastAPI EventHub and ReplyCoordinator
       -> Codex App Server for ordinary Codex text replies
       -> Node 127.0.0.1:8092 only when an explicit executor/settings/Push action is needed

Node 127.0.0.1:8092
  -> explicitly named Codex attachment or Claude/provider execution
  -> provider credential configuration
  -> Web Push subscription storage and delivery
```

FastAPI-to-Node requests carry `X-Sienna-Internal`. `start-relay.ps1` generates at least 32 bytes with the operating system's cryptographically secure random-number generator for every launch and inherits the encoded value into both child processes. The secret exists only in process memory: it is never written to `.env`, a database, a settings file, stdout, stderr, or an application log. Node rejects every route without a constant-time match.

## Public authentication contract

FastAPI reads `RELAY_SECRET` from the existing environment. The browser login flow and cookie name remain compatible:

1. The user sends `POST /relay/app/session` with `Authorization: Bearer <relay secret>`.
2. FastAPI verifies the bearer value with constant-time comparison.
3. FastAPI issues `sienna_session=<expiry>.<nonce>.<signature>`.
4. The signature is HMAC-SHA256 over `<expiry>.<nonce>` using `RELAY_SECRET`.
5. The cookie remains `HttpOnly`, `SameSite=Strict`, `Path=/relay/`, and valid for 30 days.
6. `Secure` is set for HTTPS, an HTTPS forwarded protocol, or a non-localhost host.
7. Later `/relay/*` requests may authenticate with the bearer value or a valid unexpired cookie.

All `/relay/*` paths, including `/relay/healthz` and the session endpoint itself, require authentication, matching the current behavior. Static PWA files outside `/relay/*` remain readable so the login screen can load.

For non-GET/HEAD requests, `Sec-Fetch-Site: cross-site` is rejected with 403 before the route reads or acts on the request body. Invalid or malformed credentials return the existing JSON shape `{ "error": "unauthorized" }`. Public failures continue using `{ "error": "..." }` so the current frontend remains compatible.

The authentication implementation lives in one small FastAPI-side module so token parsing, HMAC verification, Cookie creation, and middleware behavior can be tested without starting either service.

## Public FastAPI routes

FastAPI exposes the existing browser contract directly:

| Method and path | Owner and behavior |
|---|---|
| `GET /relay/healthz` | FastAPI authenticated health response |
| `POST /relay/app/session` | FastAPI Relay-key login and Cookie issuance |
| `GET /relay/app/settings` | FastAPI authenticates, then requests safe executor configuration from Node |
| `PUT /relay/app/settings/claude/{provider}` | FastAPI enforces global reply-idle state, then sends an explicit configuration update to Node |
| `GET /relay/app/conversations` | FastAPI reads SQLite directly |
| `PATCH/DELETE /relay/app/conversations/{id}` | FastAPI ReplyCoordinator mutates or deletes directly |
| `GET /relay/app/history` | FastAPI reads SQLite and returns the existing public message shape |
| `GET /relay/app/stream` | FastAPI streams its EventHub directly with no Node proxy |
| `POST /relay/app/send` | FastAPI validates, stores, publishes, and queues the reply directly |
| `POST /relay/app/upload` | FastAPI AttachmentStore validates and stores bytes directly |
| `GET /relay/uploads/{stored_name}` | FastAPI serves an authenticated attachment directly |
| `GET /relay/app/vapid_public` | FastAPI requests the public key from Node |
| `POST /relay/app/subscribe` | FastAPI accepts the public request and sends a structured subscription command to Node |
| `POST /relay/app/unsubscribe` | FastAPI sends a structured removal command to Node |
| `POST /relay/app/push_test` | FastAPI asks Node to execute the generic test notification |

The current unauthenticated FastAPI `/internal/storage/*`, `/internal/attachments/*`, `/internal/events/*`, and `/internal/replies/*` transport routes are removed because no component consumes them after FastAPI becomes public. Their Python storage, attachment, event, and reply implementations remain; only the obsolete HTTP bridge surface is deleted.

The unauthenticated `/health` route is also removed from the public listener. The authenticated `/relay/healthz` route is the public health contract.

## Static PWA delivery

FastAPI mounts the existing `web` directory after all API routes using Starlette/FastAPI's native static file support. It serves `/` as `index.html` and preserves direct asset paths such as `/app.js`, `/styles.css`, `/manifest.webmanifest`, icons, and `/sw.js`.

Path traversal is delegated to the native static file implementation instead of reproducing Node path normalization. `index.html` and `sw.js` use `no-cache`; versionless static assets may keep the existing one-day public cache. The service worker continues to bypass `/relay/*` and therefore needs no API behavior change.

## Node internal API

The Node server is renamed and reduced to an internal executor service. Every route requires `X-Sienna-Internal`:

- `GET /internal/health`
- `GET /internal/providers`
- `POST /internal/provider/reply`
- `GET /internal/settings`
- `PUT /internal/settings/claude/{provider}`
- `GET /internal/push/public-key`
- `POST /internal/push/subscriptions`
- `DELETE /internal/push/subscriptions`
- `POST /internal/push/test`
- `POST /internal/push/reply`

Provider settings continue to be stored only in the backend settings file and never returned with API keys. Web Push subscriptions continue to use the existing `push_subscriptions` table. FastAPI passes only an explicit executor action and structured fields. Node has no fallback public route, no static file handler, no Cookie parser, no bearer Relay-secret logic, and no `/relay/*` path.

The old Node FastAPI clients for storage, SSE, and reply coordination are deleted because public requests no longer cross Node on their way to FastAPI.

## Failure behavior

- A missing `RELAY_SECRET` prevents FastAPI startup rather than creating an unauthenticated public service.
- A missing `SIENNA_INTERNAL_SECRET` prevents Node internal startup.
- If Node is unavailable, authenticated static PWA delivery, SQLite history, conversations, attachments, SSE, and ordinary Codex text chat remain available.
- When Node is unavailable, non-Codex providers, provider settings, and Push operations fail with a generic 503 response. Secrets and internal URLs are never returned to the browser.
- Reply notification failure remains non-fatal and never changes the stored assistant reply.
- Provider-setting changes remain blocked while any reply is active; this decision stays in FastAPI.
- Invalid browser credentials are rejected before database, attachment, provider, or Push work begins.

## Startup and port ownership

`start-relay.ps1` remains the single launcher:

1. Load the existing `.env` into the process without printing values.
2. Read the user-level Xinchao token as today.
3. Generate `SIENNA_INTERNAL_SECRET` from at least 32 cryptographically secure random bytes. Keep it only in the inherited process environment and never print or persist it.
4. Set FastAPI's public port to `8787` and Node's loopback-only internal port to `8092`, with environment overrides allowed only through the existing launch variables.
5. Start Node hidden on `127.0.0.1:8092`.
6. Poll authenticated `/internal/health` until Node is ready.
7. Run Uvicorn in the foreground on `127.0.0.1:8787`.
8. Stop the Node child when Uvicorn or the launcher exits.

Keeping FastAPI on `8787` means no Tailscale rule needs to change. The existing scheduled task command already points to `start-relay.ps1`; this slice changes the script behavior but does not enable the currently disabled task.

## Deletions required for completion

The slice is not complete while any replaced public Node path remains. After validation, delete:

- Node `authorized` and all HMAC/Cookie session code;
- Node cross-site browser request handling;
- Node `/relay/*` routes;
- Node static PWA serving and MIME/path helpers;
- Node FastAPI storage, event, and reply proxy clients;
- FastAPI's obsolete internal storage, attachment, event, and reply HTTP bridge routes;
- tests that only exercise deleted proxy behavior.

Retain only code still used by Node's internal provider/settings/Push responsibilities. Git history is the rollback mechanism; no `legacy`, `old`, backup file, or commented-out implementation is kept.

## Verification

Automated checks must prove:

- the login endpoint rejects a wrong Relay key and issues the compatible secure Cookie for a correct key;
- expired, malformed, or incorrectly signed Cookies receive 401;
- cross-site mutations receive 403;
- static PWA files load without authentication while every `/relay/*` route is protected;
- conversations, history, send, upload, download, and SSE execute directly in FastAPI;
- the SSE stream publishes each user and assistant message once;
- provider selection, busy state, message ordering, and memory decisions remain in FastAPI;
- Node rejects an absent or incorrect internal secret;
- Node executes only an explicitly named provider job;
- Node settings responses never include API keys;
- Web Push subscription and notification behavior remains compatible;
- behavior tests prove browser authentication, Cookie expiry/signature handling, CSRF rejection, direct FastAPI routes, SSE uniqueness, internal Node authentication, provider execution, and Push behavior;
- only after those behavior tests pass, source scans confirm that no Node browser Cookie, HMAC, `/relay/*`, static-server, or FastAPI proxy code remains; source scans are cleanup evidence and never substitute for behavior tests;
- Python and Node full test suites pass with no skipped migration tests;
- `start-relay.ps1` parses in Windows PowerShell 5.1;
- a real temporary-port smoke test logs in through FastAPI, opens SSE, sends one Codex message, receives exactly one user event and one assistant event, and finds exactly two SQLite messages;
- the real smoke uses a temporary database and upload directory and leaves no background process behind.

## Activation and rollback

Implementation and testing use temporary ports and data first. The code commit does not enable the disabled Windows task and does not change Tailscale. Because public FastAPI retains port `8787`, activation later consists only of running the existing launcher or explicitly enabling the task when Sienna asks.

Rollback is the previous local Git commit plus the unchanged SQLite database and upload directory. No data transformation is required by this slice.
