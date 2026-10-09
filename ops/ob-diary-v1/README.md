# OB diary v1 overlay

Sienna Memory Writer uses the dedicated `diary_write` MCP tool. It never calls
OB semantic merge or a second metadata LLM. The existing BucketManager,
SourceStore and filesystem lease implement persistence and concurrency.

## Contract

- Required arguments: `source_content`, conversation `scope`, `policy_version`,
  and validated `items`. Quotes retain their message IDs on input; canonical
  source documents retain message IDs, roles and timestamps for traceability.
- Whole-batch validation happens before any bucket creation. No truncation of
  quotes or oversized fields; incompatible input is rejected.
- A SHA-256 identity covers scope, policy, immutable source reference and the
  complete validated item, including quotes and evidence ranges. It is also the
  identity checked in metadata; its first 32 hex characters form the preferred
  bucket ID to leave room for Chinese filenames. The full fingerprint is checked
  on a collision. The normal OB source and bucket stores remain canonical.
- Existing IDs are verified against their stored contents and metadata before
  returning `duplicate`. Modified or soft-deleted targets fail closed; they are
  never overwritten or resurrected. The filesystem lease covers check/create.
- Different evidence or details create independent buckets. Search similarity is
  only informational. Existing ordinary hold/grow calls cannot merge into buckets
  with `source_tool=sienna_diary`; explicit editing and other OB lifecycle tools
  are outside this Writer guarantee.
- JSON receipt schema 1 includes ordered per-item ID, fingerprint and
  `created`/`duplicate` action. Unknown/partial/invalid receipts fail in Home.
- No fallback to ordinary hold/grow. Partial writes or timeouts remain uncertain
  in Home and are not automatically retried. OB exact replay itself is idempotent,
  but this change does not introduce a UI for resolving uncertain batches.
- It is deliberately conservative: paraphrases, different selected source
  documents or policy versions can produce additional entries. No historical
  merge, rewrite, backfill or semantic consolidation is performed.

## Deployment on 2026-10-10

Runtime: OB 3.6.14 in `ombre-brain`, source at `/app/buckets/_app/src`.
This is NOT the older vendored `xinchao-nian-lab/ombre-brain/src` tree.
Do not rebuild OB from that tree.

`install.py <staged-src>` applies only to the two exact baseline hashes recorded
in the script. It adds the server registration and ordinary-merge protection,
then copies `diary.py` into `tools/diary.py`. An unknown baseline is rejected.
It is a version-specific overlay, not a general upgrade tool.

Installed files: `server.py`, `tools/_common.py`, `tools/diary.py`.
Gateway whitelist, label and tests live in
`D:\Codex\xinchao-nian-lab\xinchao` and were built/deployed separately with
`docker compose up -d --no-deps dynamic-mind`.

Before deployment, Relay, gateway and OB were stopped. The complete OB volume
was copied to:

`D:\Codex\sienna-ai-pwa\output\ob-diary-v1-20261010\buckets-before`

This PRIVATE backup includes settings and original evidence. Do not publish it.
It is under the git-ignored `output/` directory. A post-deployment snapshot is
`buckets-after`; all 28 existing memory/source files matched their pre-deploy hashes.
The old gateway image is `xinchao-nian/dynamic-mind:before-diary-v1-20261010`.

For a code rollback, stop the affected services, restore only the backed-up
`_app/src/server.py` and `_app/src/tools/_common.py`, and start OB again. Do not
restore the entire data volume over newly written memories. The unused new module
can remain. Restore/redeploy the tagged gateway image if needed. Home intentionally
fails closed when `diary_write` is unavailable: pause Writer use until the overlay
is repaired, rather than falling back to unsafe merge.

OB updates may replace its `_app` code. Revalidate/reapply this overlay against
the new runtime before using Writer; do not disable the baseline hash check.

## Verification

- Home: 107 unittest cases.
- Gateway: 116 Node test cases.
- `test_diary.py`: 8 tests using the actual deployed OB storage code and a
  TemporaryDirectory. Concurrent/restart replay, new details, malformed batches,
  changed/deleted targets, ordinary-merge exclusion, and partial-failure replay.
  No configured LLM or embedding engine, no production memory writes.
- `verify_live.py`: authenticated gateway schema discovery and invalid empty-batch
  rejection before source persistence. Requires the existing DYNAMIC_MIND_TOKEN
  environment variable; it never prints the credential.
- Relay authenticated health check succeeded after restart.

No real third-party Writer evidence was sent. Phone PWA, public entry and real
model availability were not retested in this change.
