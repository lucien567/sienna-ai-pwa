"""Small recoverable transaction for a fixed set of local files."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat


TRANSACTION_DIR = ".mv2-reliable-transaction"


class TransactionError(RuntimeError):
    pass


def _digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _fsync_directory(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _write_synced(path: Path, value: bytes, mode: int = 0o644) -> None:
    with path.open("xb") as handle:
        handle.write(value)
        handle.flush()
        os.fsync(handle.fileno())
    path.chmod(mode)


def _write_journal(directory: Path, journal: dict) -> None:
    temporary = directory / "journal.tmp"
    if temporary.exists():
        temporary.unlink()
    value = json.dumps(journal, sort_keys=True).encode("utf-8")
    _write_synced(temporary, value)
    os.replace(temporary, directory / "journal.json")
    _fsync_directory(directory)


def _target(root: Path, relative: str) -> Path:
    if (
        not isinstance(relative, str)
        or not relative
        or Path(relative).is_absolute()
        or ".." in Path(relative).parts
    ):
        raise TransactionError("Invalid path in installer transaction")
    target = (root / relative).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise TransactionError("Installer transaction path escapes its root") from None
    return target


def _matches(path: Path, expected: str | None) -> bool:
    if expected is None:
        return not path.exists()
    return path.is_file() and _digest_bytes(path.read_bytes()) == expected


def _read_journal(directory: Path) -> dict:
    try:
        journal = json.loads((directory / "journal.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TransactionError("Installer transaction journal is unreadable") from exc
    if (
        not isinstance(journal, dict)
        or journal.get("schema") != 1
        or journal.get("phase") not in {"prepared", "committed"}
        or not isinstance(journal.get("entries"), list)
    ):
        raise TransactionError("Installer transaction journal is invalid")
    return journal


def _remove_transaction(directory: Path) -> None:
    shutil.rmtree(directory)
    _fsync_directory(directory.parent)


def recover_pending(root: Path) -> str:
    """Recover a recognized interrupted operation before inspecting state."""
    root = root.resolve()
    directory = root / TRANSACTION_DIR
    if not directory.exists():
        return "none"
    journal_path = directory / "journal.json"
    if not journal_path.exists():
        # Targets are never changed before the prepared journal is durable.
        _remove_transaction(directory)
        return "discarded_unprepared"

    journal = _read_journal(directory)
    entries = journal["entries"]
    checked: list[tuple[dict, Path]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise TransactionError("Installer transaction entry is invalid")
        target = _target(root, entry.get("path"))
        original = entry.get("original_sha256")
        desired = entry.get("desired_sha256")
        current_is_original = _matches(target, original)
        current_is_desired = _matches(target, desired)
        if not (
            (original is None or isinstance(original, str))
            and (desired is None or isinstance(desired, str))
            and (current_is_original or current_is_desired)
        ):
            raise TransactionError(
                f"Interrupted transaction found an unknown target state: {entry.get('path')}"
            )
        if journal["phase"] == "prepared" and original is not None and not current_is_original:
            backup_name = entry.get("backup")
            if not isinstance(backup_name, str) or not backup_name:
                raise TransactionError(
                    f"Interrupted transaction backup is missing: {entry.get('path')}"
                )
            backup = directory / backup_name
            if not backup.is_file() or _digest_bytes(backup.read_bytes()) != original:
                raise TransactionError(
                    f"Interrupted transaction backup is invalid: {entry.get('path')}"
                )
        checked.append((entry, target))

    if journal["phase"] == "committed":
        if not all(_matches(target, entry.get("desired_sha256")) for entry, target in checked):
            raise TransactionError("Committed installer transaction does not match its targets")
        _remove_transaction(directory)
        return "committed"

    for index, (entry, target) in enumerate(checked):
        original = entry.get("original_sha256")
        if _matches(target, original):
            continue
        if original is None:
            target.unlink()
        else:
            backup = directory / entry["backup"]
            restore = directory / f"{index:03d}.restore"
            if restore.exists():
                restore.unlink()
            _write_synced(restore, backup.read_bytes(), int(entry["mode"]))
            os.replace(restore, target)
        _fsync_directory(target.parent)

    if not all(_matches(target, entry.get("original_sha256")) for entry, target in checked):
        raise TransactionError("Interrupted installer transaction could not be restored")
    _remove_transaction(directory)
    return "rolled_back"


def _prepare_transaction(
    root: Path,
    operation: str,
    changes: list[tuple[Path, bytes | None]],
) -> tuple[Path, dict]:
    root = root.resolve()
    directory = root / TRANSACTION_DIR
    directory.mkdir()
    entries = []
    seen: set[str] = set()
    for index, (path, desired) in enumerate(changes):
        target = path.resolve()
        try:
            relative = target.relative_to(root).as_posix()
        except ValueError:
            raise TransactionError("Installer target escapes its root") from None
        if relative in seen:
            raise TransactionError(f"Duplicate installer target: {relative}")
        seen.add(relative)
        original = target.read_bytes() if target.is_file() else None
        if target.exists() and original is None:
            raise TransactionError(f"Installer target is not a regular file: {relative}")
        mode = stat.S_IMODE(target.stat().st_mode) if original is not None else 0o644
        backup_name = f"{index:03d}.backup" if original is not None else None
        stage_name = f"{index:03d}.stage" if desired is not None else None
        if original is not None:
            _write_synced(directory / backup_name, original, mode)
        if desired is not None:
            _write_synced(directory / stage_name, desired, mode)
        entries.append({
            "path": relative,
            "original_sha256": _digest_bytes(original) if original is not None else None,
            "desired_sha256": _digest_bytes(desired) if desired is not None else None,
            "backup": backup_name,
            "stage": stage_name,
            "mode": mode,
        })
    journal = {"schema": 1, "phase": "prepared", "operation": operation, "entries": entries}
    _write_journal(directory, journal)
    _fsync_directory(root)
    return directory, journal


def _replace_target(directory: Path, target: Path, entry: dict) -> None:
    if entry["desired_sha256"] is None:
        target.unlink()
    else:
        os.replace(directory / entry["stage"], target)
    _fsync_directory(target.parent)


def apply_transaction(
    root: Path,
    operation: str,
    changes: list[tuple[Path, bytes | None]],
) -> None:
    root = root.resolve()
    recover_pending(root)
    directory, journal = _prepare_transaction(root, operation, changes)
    try:
        for entry in journal["entries"]:
            target = _target(root, entry["path"])
            if not _matches(target, entry["original_sha256"]):
                raise TransactionError(f"Installer target changed during commit: {entry['path']}")
            _replace_target(directory, target, entry)
        if not all(
            _matches(_target(root, entry["path"]), entry["desired_sha256"])
            for entry in journal["entries"]
        ):
            raise TransactionError("Installer transaction verification failed")
        journal["phase"] = "committed"
        _write_journal(directory, journal)
    except Exception as exc:
        outcome = recover_pending(root)
        if outcome != "rolled_back":
            raise TransactionError(
                f"{operation} failed; recovery outcome was {outcome}"
            ) from exc
        raise TransactionError(f"{operation} failed; original files restored") from exc

    try:
        _remove_transaction(directory)
    except OSError as exc:
        raise TransactionError(
            f"{operation} committed; rerun once to clean its transaction record"
        ) from exc
