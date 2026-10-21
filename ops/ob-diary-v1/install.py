"""Apply this narrow overlay only to the verified OB 3.6.14 runtime source."""
import hashlib
from pathlib import Path
import shutil
import sys

root = Path(sys.argv[1]).resolve()
checks = {
    "server.py": "02107c88da366840c08b98bf8493910c57fb01f7cede781d431d187c914b83ed",
    "tools/_common.py": "24d69d6a6e51d82d0a75c49c4d0ede5835d798a8b9abfbbbe1b9a86884cf218e",
}
for name, expected in checks.items():
    if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Unrecognized OB baseline: {name}; do not overwrite")
registration = '''@mcp.tool()
async def diary_write(source_content: str, scope: str, policy_version: str, items: list) -> str:
    """Write validated diary events without semantic merge. Exact evidence and payload only dedupe.
    Returns JSON schema 1 with per-item bucket_id, fingerprint, and created/duplicate action.
    No LLM analysis; use only after the independent Writer and local evidence validation.
    """
    from tools.diary import dispatch
    begin_warnings()
    try:
        return await dispatch(source_content, scope, policy_version, items)
    except ToolInputError:
        raise
    except Exception:
        raise ToolInputError("Diary write result uncertain; manual review required") from None
    finally:
        pop_warnings()


'''
server = (root / "server.py").read_text(encoding="utf-8")
anchor = "@mcp.tool()\nasync def hold("
assert server.count(anchor) == 1
(root / "server.py").write_text(server.replace(anchor, registration + anchor), encoding="utf-8")
common = (root / "tools/_common.py").read_text(encoding="utf-8")
anchor = 'if is_letter_bucket(bucket) or parse_bool('
assert common.count(anchor) == 1
common = common.replace(anchor, 'if metadata.get("source_tool") == "sienna_diary" or is_letter_bucket(bucket) or parse_bool(')
(root / "tools/_common.py").write_text(common, encoding="utf-8")
shutil.copyfile(Path(__file__).with_name("diary.py"), root / "tools/diary.py")
print("OB diary v1 overlay installed")
