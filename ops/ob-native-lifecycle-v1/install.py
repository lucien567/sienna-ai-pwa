"""Narrow, reversible OB 3.6.14 native grow/I safety patch.

Patch only verified runtime files. The existing reliable and diary overlays remain
independent; this installer never touches bucket data or configuration.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ob-reliable-retrieval-v1"))
from atomic_install import TransactionError, apply_transaction, recover_pending  # noqa: E402


BASELINE = {
    "server.py": "d03ca36dc9cfbe7e1a1ab9e5bae6cc1865901e5a6f27d1480c043d9b8a264c83",
    "bucket_manager.py": "232554acf2345fd8a35f240a45ae36467d57fbe199e6556a9bae3bd8477c6d45",
    "tools/grow/__init__.py": "30d5ca8377234a1d902af37cf84eca340e6a3d155d7edc02bee6ebe53a5ee45c",
    "tools/grow/core.py": "c9e2f1b60ff4cdb967afb946e3e053be96f76cf5a5d5d4f7899f67f756c97865",
    "tools/i/core.py": "f048160cbccf668fcefdeb63ffbcc26fb233943ae5b3e317004044742c2a54e3",
}
INSTALLED = {
    "server.py": "570eccbf80c0dc36e330f82ae05309e23f451cf69db1c99d607e1e68024bdb12",
    "bucket_manager.py": "529a6549b875cd3f39b6465ed78901e6f931581de9ff397c5d7a4666de7c3a33",
    "tools/grow/__init__.py": "b28e73bc11119235d852f99d6375cacf7242119684bc6625c3877d2991d01468",
    "tools/grow/core.py": "b1d4632c8cc841b9d205953bb8ae23747863f7d67ddb3241576b8a810d1ed362",
    "tools/i/core.py": "872bf6dfd0af2e051b6c1a1d217d2131d780e39cc2329c53bf579b8c70b3800c",
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError(f"OB 3.6.14 patch anchor count={source.count(old)}: {old[:75]!r}")
    return source.replace(old, new)


def patched(name: str, original: bytes) -> bytes:
    if digest(original) != BASELINE[name]:
        raise ValueError(f"Unrecognized OB baseline: {name}")
    newline = "\r\n" if b"\r\n" in original else "\n"
    text = original.decode("utf-8").replace("\r\n", "\n")
    if name == "bucket_manager.py":
        text = replace_once(
            text,
            '"i_stage", "i_dream_dates", "i_promoted_to", "i_from_candidate"):',
            '"i_stage", "i_dream_dates", "i_promoted_to", "i_from_candidate",\n'
            '                  "i_supersedes", "i_disputed_by", "i_superseded_by"):',
        )
    elif name == "tools/i/core.py":
        text = replace_once(
            text,
            '    try:\n        await rt.bucket_mgr.update(new_id, **promoted_marks)\n'
            '    except Exception as e:\n        rt.logger.warning(f"I promoted bucket metadata write failed for {new_id}: {e}")',
            '    try:\n        marked = await rt.bucket_mgr.update(new_id, **promoted_marks)\n'
            '        observed = await rt.bucket_mgr.get(new_id)\n'
            '        metadata = (observed or {}).get("metadata") or {}\n'
            '        if not marked or any(metadata.get(key) != value for key, value in promoted_marks.items()):\n'
            '            raise RuntimeError("promoted metadata did not persist")\n'
            '    except Exception as e:\n'
            '        rt.logger.warning(f"I promoted bucket metadata write failed for {new_id}: {e}")\n'
            '        return f"⚠️ 正式 I 桶 {new_id} 已创建，但元数据状态不确定；请人工核对，不要重试。"',
        )
        text = replace_once(
            text,
            '            await rt.bucket_mgr.update(chain_target, i_superseded_by=new_id)\n'
            '            chain_note = f"\\n{chain_target} 从此不再是当前的自我认知，但原样留着。"',
            '            linked = await rt.bucket_mgr.update(chain_target, i_superseded_by=new_id)\n'
            '            observed = await rt.bucket_mgr.get(chain_target)\n'
            '            if not linked or superseded_by(observed or {}) != new_id:\n'
            '                raise RuntimeError("supersede metadata did not persist")\n'
            '            chain_note = f"\\n{chain_target} 从此不再是当前的自我认知，但原样留着。"',
        )
        text = replace_once(
            text,
            '    try:\n        await rt.bucket_mgr.update(\n'
            '            bucket_id,\n            i_stage="promoted",\n'
            '            i_promoted_to=new_id,\n            resolved=True,\n        )\n'
            '    except Exception as e:\n        rt.logger.warning(f"I candidate close-out failed for {bucket_id}: {e}")',
            '    try:\n        closed = await rt.bucket_mgr.update(\n'
            '            bucket_id,\n            i_stage="promoted",\n'
            '            i_promoted_to=new_id,\n            resolved=True,\n        )\n'
            '        observed = await rt.bucket_mgr.get(bucket_id)\n'
            '        metadata = (observed or {}).get("metadata") or {}\n'
            '        if not closed or metadata.get("i_stage") != "promoted" or metadata.get("i_promoted_to") != new_id:\n'
            '            raise RuntimeError("candidate close-out did not persist")\n'
            '    except Exception as e:\n'
            '        rt.logger.warning(f"I candidate close-out failed for {bucket_id}: {e}")\n'
            '        return f"⚠️ 正式 I 桶 {new_id} 已创建，但候选 {bucket_id} 关闭状态不确定；请人工核对，不要重试。"',
        )
    elif name == "server.py":
        text = replace_once(
            text,
            'async def grow(\n    content: str = "", items: Optional[list] = None, test_data: Optional[bool] = False\n) -> str:',
            'async def grow(\n    content: str = "", items: Optional[list] = None, test_data: Optional[bool] = False,\n'
            '    verified_source: Optional[bool] = False, machine_receipt: Optional[bool] = False,\n'
            '    approved_dehydration_host: Optional[str] = "",\n) -> str:',
        )
        text = replace_once(
            text,
            '        _t_grow.dispatch(content, items=items, test_data=test_data),',
            '        _t_grow.dispatch(content, items=items, test_data=test_data,\n'
            '                         verified_source=verified_source, machine_receipt=machine_receipt,\n'
            '                         approved_dehydration_host=approved_dehydration_host),',
        )
        text = replace_once(
            text,
            '    return await _with_notice(\n        _t_grow.dispatch(content, items=items, test_data=test_data,',
            '    if machine_receipt:\n'
            '        return await _t_grow.dispatch(\n'
            '            content, items=items, test_data=test_data,\n'
            '            verified_source=verified_source, machine_receipt=True,\n'
            '            approved_dehydration_host=approved_dehydration_host,\n'
            '        )\n'
            '    return await _with_notice(\n        _t_grow.dispatch(content, items=items, test_data=test_data,',
        )
    elif name == "tools/grow/__init__.py":
        text = replace_once(text, 'from typing import Optional\n',
                            'from typing import Optional\nimport hashlib\nimport json\nimport re\nfrom urllib.parse import urlsplit\n')
        text = replace_once(
            text,
            'from .retry_guard import request_fingerprint, run_once',
            'from .retry_guard import request_fingerprint, run_once, _REUSED_RESULT_PREFIX, _IN_PROGRESS_MESSAGE',
        )
        text = replace_once(
            text,
            'async def dispatch(\n    content: str = "", items: Optional[list] = None, test_data: bool = False\n) -> str:',
            'async def dispatch(\n    content: str = "", items: Optional[list] = None, test_data: bool = False,\n'
            '    verified_source: bool = False, machine_receipt: bool = False,\n'
            '    approved_dehydration_host: str = "",\n) -> str:',
        )
        text = replace_once(
            text,
            '    await rt.decay_engine.ensure_started()\n\n    # 预拆分模式',
            '    await rt.decay_engine.ensure_started()\n'
            '    if (verified_source or machine_receipt) and (not verified_source or not machine_receipt or items):\n'
            '        raise ToolInputError("verified_source and machine_receipt require raw content without items")\n'
            '    if verified_source:\n'
            '        destination = urlsplit(str(getattr(rt.dehydrator, "base_url", "")))\n'
            '        approved = str(approved_dehydration_host or "").strip().lower()\n'
            '        if (destination.scheme != "https" or destination.hostname != approved\n'
            '                or not re.fullmatch(r"[a-z0-9.-]+", approved)):\n'
            '            raise ToolInputError("native digest destination is not explicitly approved")\n\n'
            '    # 预拆分模式',
        )
        text = replace_once(
            text,
            '    if len(content.strip()) < 30:\n        return await run_once(',
            '    if verified_source and len(content.strip()) < 30:\n'
            '        raise ToolInputError("verified source is too short for native grow digest")\n'
            '    if len(content.strip()) < 30:\n        return await run_once(',
        )
        text = replace_once(
            text,
            '        lambda: grow_core(content, test_data=test_data),',
            '        lambda: grow_core(content, test_data=test_data,\n'
            '                          verified_source=verified_source, machine_receipt=machine_receipt),',
        )
        text = replace_once(
            text,
            '    fingerprint = request_fingerprint(\n        content=content, items=None, test_data=test_data\n    )',
            '    fingerprint = request_fingerprint(\n        content=content, items=None, test_data=test_data\n    )\n'
            '    if verified_source:\n'
            '        fingerprint = hashlib.sha256(("verified-source-v1:" + fingerprint).encode()).hexdigest()',
        )
        text = replace_once(
            text,
            '    return await run_once(\n        fingerprint,\n'
            '        lambda: grow_core(content, test_data=test_data,\n'
            '                          verified_source=verified_source, machine_receipt=machine_receipt),\n'
            '    )',
            '    result = await run_once(\n        fingerprint,\n'
            '        lambda: grow_core(content, test_data=test_data,\n'
            '                          verified_source=verified_source, machine_receipt=machine_receipt),\n'
            '    )\n'
            '    if machine_receipt and result == _IN_PROGRESS_MESSAGE:\n'
            '        return json.dumps({"schema": 1, "tool": "grow", "success": False, "status": "in_progress"})\n'
            '    if machine_receipt and result.startswith(_REUSED_RESULT_PREFIX):\n'
            '        receipt = json.loads(result[len(_REUSED_RESULT_PREFIX):])\n'
            '        receipt["duplicate_request"] = True\n'
            '        return json.dumps(receipt, ensure_ascii=False)\n'
            '    return result',
        )
    elif name == "tools/grow/core.py":
        text = replace_once(text, 'import asyncio\nimport uuid', 'import asyncio\nimport json\nimport uuid')
        text = replace_once(
            text,
            'async def grow_core(content: str, test_data: bool = False) -> str:',
            'async def grow_core(content: str, test_data: bool = False, *,\n'
            '                    verified_source: bool = False, machine_receipt: bool = False) -> str:',
        )
        text = replace_once(
            text,
            '            item["_source_ranges"] = [r for r in ranges if r[1] <= line_count]\n'
            '        source_ref = rt.source_store.put(content)',
            '            item["_source_ranges"] = [r for r in ranges if r[1] <= line_count]\n'
            '            if verified_source and not item["_source_ranges"]:\n'
            '                raise ToolInputError("native digest item has no valid source range")\n'
            '        source_ref = rt.source_store.put(content)',
        )
        text = replace_once(
            text,
            '    except (OSError, ValueError) as exc:\n        # 原文存不下不该让整批记忆丢掉',
            '    except (OSError, ValueError) as exc:\n'
            '        if verified_source:\n'
            '            raise ToolInputError("raw source evidence was not persisted; no memory created") from exc\n'
            '        # 原文存不下不该让整批记忆丢掉',
        )
        text = replace_once(
            text,
            '            "merged": is_merged,\n            "embed_warn": embed_warn,\n'
            '            "dup_check": None if is_merged else (result_name, item["content"]),',
            '            "merged": is_merged,\n            "bucket_id": result_name,\n'
            '            "embed_warn": embed_warn,\n'
            '            "dup_check": None if is_merged else (result_name, item["content"]),',
        )
        text = replace_once(
            text,
            '    summary = f"{len(items)}条|新{created}合{merged} batch:{batch_id}\\n" + "\\n".join(results)',
            '    if machine_receipt:\n'
            '        return json.dumps({"schema": 1, "tool": "grow",\n'
            '            "success": created + merged == len(items) and not embed_warnings,\n'
            '            "source_ref": source_ref, "batch_id": batch_id,\n'
            '            "items": [{"bucket_id": outcome.get("bucket_id", ""),\n'
            '                       "action": "merged" if outcome.get("merged") else "created"}\n'
            '                      for outcome in outcomes if outcome.get("bucket_id")],\n'
            '            "expected_items": len(items),\n'
            '            "embedding_warnings": len(embed_warnings)}, ensure_ascii=False)\n'
            '    summary = f"{len(items)}条|新{created}合{merged} batch:{batch_id}\\n" + "\\n".join(results)',
        )
    return text.replace("\n", newline).encode("utf-8")


def main(root: Path, rollback_root: Path | None = None) -> None:
    root = root.resolve()
    if (root.parent / "VERSION").read_text(encoding="utf-8").strip() != "3.6.14":
        raise SystemExit("Unsupported OB version")
    recover_pending(root)
    hashes = {name: digest((root / name).read_bytes()) for name in BASELINE}
    if hashes == BASELINE:
        state = "baseline"
    elif hashes == INSTALLED:
        state = "installed"
    else:
        raise SystemExit("Mixed or unrecognized OB native lifecycle state; refusing to overwrite")
    if rollback_root is None:
        if state == "installed":
            print("OB native lifecycle already installed")
            return
        changes = [(root / name, patched(name, (root / name).read_bytes())) for name in BASELINE]
        desired = INSTALLED
    else:
        if state == "baseline":
            print("OB native lifecycle already rolled back")
            return
        rollback_root = rollback_root.resolve()
        originals = {name: (rollback_root / name).read_bytes() for name in BASELINE}
        if {name: digest(value) for name, value in originals.items()} != BASELINE:
            raise SystemExit("Rollback source hashes do not match verified OB 3.6.14 baseline")
        if {name: digest(patched(name, value)) for name, value in originals.items()} != INSTALLED:
            raise SystemExit("Rollback source cannot reproduce installed files")
        changes = [(root / name, originals[name]) for name in BASELINE]
        desired = BASELINE
    if {str(path.relative_to(root)).replace("\\", "/"): digest(value)
        for path, value in changes} != desired:
        raise SystemExit("Prepared OB patch hashes do not match verified installation")
    apply_transaction(root, "OB native lifecycle rollback" if rollback_root else "OB native lifecycle install", changes)
    if {name: digest((root / name).read_bytes()) for name in BASELINE} != desired:
        raise TransactionError("OB native lifecycle final state is invalid")
    print("OB native lifecycle " + ("rolled back" if rollback_root else "installed"))


if __name__ == "__main__":
    if not (len(sys.argv) == 2 or (len(sys.argv) == 4 and sys.argv[2] == "--rollback-from")):
        raise SystemExit("usage: install.py <ob-runtime-src> [--rollback-from <verified-backup-src>]")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[3]) if len(sys.argv) == 4 else None)
    except (TransactionError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
