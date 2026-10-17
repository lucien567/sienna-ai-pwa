# OB reliable retrieval v1 overlay

This package adds the MV2-01 automatic reliable-retrieval path without changing
the existing manual `breath_search` path or the `diary_write` overlay.

## Contract and safety boundary

The new MCP tool is `breath_reliable`. It returns schema `1` JSON only and
separates candidate recall, direct-evidence admission, and final ranking. Every
candidate carries a stable bucket ID and an admission decision. The response
also reports whether the semantic service was available.

Admission proves retrieval relevance only. It never proves that a memory is a
historically true event; every returned result therefore has
`historical_fact_proof: false`. Automatic policy exclusions such as
`dont_surface` and `digested` are rejected before evidence admission. Random
drift, recency, importance, and emotion are not admission signals.

The Home adapter in `server/integrations.py` accepts only this machine contract.
Missing IDs, unsupported schemas, inconsistent evidence, malformed results, or
tool failures return an empty result. Display text is never treated as evidence.

## Pinned runtime baselines

- Ombre Brain: `3.6.14`
- Xinchao gateway: `3.3.9`
- OB `server.py`: `c1c161dee6270782bde97b5fc27a3942b2a817261229543b0be83da58918a3f2`
- OB `tools/breath/evidence.py`: `bd2a6fcd3fd89dc331d84f4e6982b5a666527fdc49d030a017877fd9800056c6`
- OB `tools/breath/search.py`: `f1b0b2f5f746ddcc493ff21bd920e3cc1ddde03ada93ac5f1085734570f80ed5`
- `diary_write` V1: `1dacceb4c767a587b91b8f330bb33d8b354f41b45730a0f6f78efcf7c514ebaa`
- MV2-03 relation diary: `6ece1f7788b67dd794c9b0ad6b8419d7cc2c8d0effaf64bfa004893acbf52607`
- Previously deployed reliable overlay: `68fa1915b5407030af1d9efa0159b6ba5ffd8e894ba92799329255366a425233`

The OB installer accepts either pinned diary version and upgrades only the
recognized previous reliable overlay. The diary hash is a precondition only:
this package never changes or rolls back the diary. Verify the live OB 3.6.14
runtime and keep a restricted copy of the previous `reliable.py` before upgrading.

## Isolated install and rollback

Run only against an extracted or isolated runtime tree. Production installation
requires separate approval.

```powershell
python ops/ob-reliable-retrieval-v1/install.py <ob-runtime>\_app\src
python ops/ob-reliable-retrieval-v1/install.py <ob-runtime>\_app\src --restore-v1 <saved-previous-reliable.py>
python ops/ob-reliable-retrieval-v1/install.py <ob-runtime>\_app\src --rollback

python ops/ob-reliable-retrieval-v1/install_gateway.py <xinchao-source>
python ops/ob-reliable-retrieval-v1/install_gateway.py <xinchao-source> --rollback
```

For an existing production installation, `--restore-v1` is the code rollback:
it verifies the previous module hash, leaves the `breath_reliable` registration
and MV2-03 diary intact, and atomically restores that module. `--rollback`
removes the tool entirely and is only for undoing a fresh installation, not for
restoring daily recall after an upgrade. After installing OB, run
`test_reliable.py` inside the saved OB 3.6.14 image.
After installing the gateway, run its full `npm test`. A rollback must restore
the pinned hashes; reinstall and rerun both suites before considering the
package recoverable.

Both installers use the same small file transaction in `atomic_install.py`.
They finish all version, hash, anchor, and desired-content checks before changing
a target. Original bytes and staged replacements are fsynced under
`.mv2-reliable-transaction`, each target is changed with a same-filesystem atomic
replace or removal, and the transaction is marked committed only after every
final hash is verified.

If a process stops while the journal is `prepared`, the next install or rollback
first restores every original byte and then retries the requested operation. If
it stops after `committed`, the next run verifies the installed bytes and only
cleans the transaction directory. An unknown target or damaged backup is never
guessed at; the installer stops and preserves the recovery material. Repeated
install and rollback commands are safe no-ops. Do not delete a transaction
directory by hand, and do not run two installer processes concurrently.

The Relay now invokes this tool for approved daily recall. An OB-only rollback
can leave the Relay requesting an unavailable tool; restore both code layers
together during a production recovery.

## Windows read-only mount gate

The production Xinchao recreate command must name every Compose selector instead
of relying on discovery from the current shell:

```powershell
docker compose `
  --project-directory D:\Codex\xinchao-nian-lab `
  --env-file D:\Codex\xinchao-nian-lab\.env `
  -p xinchao-nian-lab `
  -f D:\Codex\xinchao-nian-lab\compose.yaml `
  up -d --no-deps --no-build --force-recreate dynamic-mind
```

Before accepting the recreated container, run `verify_gateway_mount.ps1`. It
reads structured `docker inspect` fields, normalizes Windows path case and path
separators, verifies the Compose labels, image ID, read-only bind target and
effective file hash, and atomically writes a diagnostic snapshot before it
reports failure. The snapshot intentionally excludes environment variables,
tokens, logs, memory bodies and diary content.

```powershell
.\ops\ob-reliable-retrieval-v1\verify_gateway_mount.ps1 `
  -ContainerName ombre-dynamic-mind `
  -ExpectedSource D:\Codex\xinchao-nian-lab\xinchao\src\mcp-protocol.js `
  -ExpectedImageId sha256:fe4c35c4f42ceceaadff802a375d9824d120efe81b4b80b157459c097ec7c434 `
  -ExpectedSha256 6a32ab16d730eb3cf0135f786b1f3a1af80482b3c460f0a231a613eca59f725b `
  -ExpectedComposeFile D:\Codex\xinchao-nian-lab\compose.yaml `
  -ExpectedProjectName xinchao-nian-lab `
  -ExpectedWorkingDirectory D:\Codex\xinchao-nian-lab `
  -SnapshotPath .\output\mv2-01\production-gateway-mount.json
```

On any deployment exception, call the same verifier with `-CaptureOnly` before
stopping or recreating containers. Only after the snapshot is saved may the
existing code-and-mount rollback run; never restore a data volume for this
overlay failure.
