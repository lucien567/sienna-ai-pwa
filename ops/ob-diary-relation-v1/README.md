# OB diary relation v1 overlay (MV2-03)

This overlay extends only the existing OB 3.6.14 `diary_write` module. It keeps
the V1 SHA-256 diary identity unchanged and adds conservative, optional links
between independent Sienna diary buckets.

## Contract

- `relation_candidates` is an optional per-item list supplied from the existing
  pre-write `breath_search`. It is not part of the diary fingerprint, content,
  evidence, quotes, meaning or bucket ID.
- Candidate IDs are hints, not proof. OB rechecks that both buckets are active
  `source_tool=sienna_diary` buckets and compares their already stored local
  content vectors. Invalid, missing, archived and non-diary targets are skipped.
- Automatic diary association emits only native `related_to` links at OB's
  existing `AUTO_RELATED_MIN_SCORE`. It never emits `same_event` or
  `continuation_of`: OB's normal automatic inference uses vector score plus
  creation-time proximity, which is insufficient evidence for those claims.
- The native `merge_auto_links`, `normalize_relation_links` and
  `BucketManager.mutate_relation_pair` paths provide target dedupe, ordered
  cross-process locks, mirrored writes and rollback if the second file write
  fails. Existing manual links are preserved.
- Relation status is added to each schema-1 receipt item. A relation failure does
  not change `success`, `created`/`duplicate`, ID or fingerprint. Exact replay can
  retry the idempotent relation without creating another diary.
- The relation check reuses the vector already stored for each bucket. For a
  newly created diary with valid candidates, it can wait up to 4 seconds for
  the content-vector job already queued by OB's running outbox. It checks both
  `is_pending(bucket_id)` and `get_embedding(bucket_id)` and requires a readable
  vector; the wait ends before the outbox's first retry interval. It does not
  enqueue work, call an LLM, generate another embedding request, merge diary
  bodies or add a second relation database. Duplicates do not wait, but can
  repair the relation once their vector is readable.

## Install and rollback

The only runtime target is `tools/diary.py`. `install.py` requires OB 3.6.14 and
the exact deployed V1 SHA-256
`1dacceb4c767a587b91b8f330bb33d8b354f41b45730a0f6f78efcf7c514ebaa`.
It stages and fsyncs the replacement beside the target, then uses one atomic
`os.replace`. An interrupted operation therefore leaves either the recognized V1
file or the recognized MV2-03 file; a recognized leftover stage is cleaned on
retry. Unknown target or stage hashes fail closed.

```powershell
python ops/ob-diary-relation-v1/install.py <ob-runtime-src>
python ops/ob-diary-relation-v1/install.py <ob-runtime-src> --rollback
```

Rollback restores only the packaged V1 `diary.py`. It must never restore an old
data volume over newer diaries. Production deployment still requires a separate
maintenance authorization and a fresh version/hash/queue/recovery preflight.

## Isolation verification

Copy only the runtime `_app` tree to a Git-ignored directory, install the overlay
there, and use a temporary bucket directory with synthetic evidence. Tests must
run with the copied OB 3.6.14 `src` first on `PYTHONPATH`:

```powershell
python -m unittest ops/ob-diary-relation-v1/test_installer.py
python -m unittest ops/ob-diary-v1/test_diary.py ops/ob-diary-relation-v1/test_diary_relation.py
```

The relation tests include OB 3.6.14's real `EmbeddingOutbox` with delayed,
failed and completed-without-vector local providers. They assert a single
enqueue/generation attempt, bounded waiting and safe diary persistence. They do
not call SiliconFlow or any other model service and never open the production
bucket directory.
