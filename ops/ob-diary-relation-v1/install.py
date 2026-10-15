"""Atomically install or roll back the MV2-03 diary relation overlay."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import sys


BASELINE_SHA256 = "1dacceb4c767a587b91b8f330bb33d8b354f41b45730a0f6f78efcf7c514ebaa"
STAGE_NAME = ".diary.py.mv2-03-stage"


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def digest(path: Path) -> str:
    return digest_bytes(path.read_bytes())


def package_files() -> tuple[bytes, bytes]:
    installed = Path(__file__).with_name("diary.py").read_bytes()
    baseline = Path(__file__).parent.parent.joinpath("ob-diary-v1", "diary.py").read_bytes()
    if digest_bytes(baseline) != BASELINE_SHA256:
        raise SystemExit("Packaged diary v1 baseline is unrecognized")
    return baseline, installed


def verify_version(root: Path) -> None:
    version = (root.parent / "VERSION").read_text(encoding="utf-8").strip()
    if version != "3.6.14":
        raise SystemExit(f"Unsupported OB version {version!r}; expected 3.6.14")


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


def _clear_recognized_stage(root: Path, allowed_hashes: set[str]) -> None:
    stage = root / "tools" / STAGE_NAME
    if not stage.exists():
        return
    if not stage.is_file() or digest(stage) not in allowed_hashes:
        raise SystemExit("Unrecognized MV2-03 staging file; refusing to continue")
    stage.unlink()
    _fsync_directory(stage.parent)


def _replace_atomic(target: Path, value: bytes) -> None:
    stage = target.with_name(STAGE_NAME)
    if stage.exists():
        raise SystemExit("MV2-03 staging file already exists")
    mode = stat.S_IMODE(target.stat().st_mode)
    with stage.open("xb") as handle:
        handle.write(value)
        handle.flush()
        os.fsync(handle.fileno())
    stage.chmod(mode)
    os.replace(stage, target)
    _fsync_directory(target.parent)


def main(root: Path, rollback: bool) -> None:
    root = root.resolve()
    verify_version(root)
    target = root / "tools" / "diary.py"
    baseline, installed = package_files()
    baseline_hash = digest_bytes(baseline)
    installed_hash = digest_bytes(installed)
    _clear_recognized_stage(root, {baseline_hash, installed_hash})
    current = digest(target)
    if current not in {baseline_hash, installed_hash}:
        raise SystemExit("Unrecognized OB diary.py baseline; do not overwrite")
    desired = baseline if rollback else installed
    if current == digest_bytes(desired):
        print("OB MV2-03 diary relation overlay already " + ("rolled back" if rollback else "installed"))
        return
    _replace_atomic(target, desired)
    if digest(target) != digest_bytes(desired):
        raise SystemExit("MV2-03 atomic replacement verification failed")
    print("OB MV2-03 diary relation overlay " + ("rolled back" if rollback else "installed"))


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != "--rollback"):
        raise SystemExit("usage: install.py <ob-runtime-src> [--rollback]")
    main(Path(sys.argv[1]), len(sys.argv) == 3)
