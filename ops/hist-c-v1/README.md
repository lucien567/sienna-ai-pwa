# HIST-C v1

`import_history.py` turns the private HIST-B evidence set into an ignored,
resumable import manifest. It validates the fixed 69-conversation / 160-story
corpus, exact quote substrings, source hashes, current-branch turn ranges and a
collision-free integer mapping of `conversation_id + node_id`.
The mapping is capped at JavaScript's 53-bit safe-integer range because every
production call crosses the Xinchao Node gateway.

The production write path remains the deployed `diary_write` contract. One
candidate is written per request, no relation is inferred during import, and a
checkpoint is saved only after the exact fingerprint receipt is verified.
Uncertain receipts stop the run without blind retry.

The manifest, evidence, receipts, backups and recall results belong under the
Git-ignored `output/` tree. They must not be committed.
