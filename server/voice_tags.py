"""Local tag data, separately scoped from credentials and model configuration."""
import hashlib
import json
import re
import uuid
from pathlib import Path

from server.tts_providers import PRESETS, TTSError

BUILTINS = Path(__file__).with_name("voice_tags_builtin.json")
FIELDS = {"id", "display_name_zh", "tag", "provider", "models", "enabled", "source", "verification_status", "category", "description", "semantic_id", "is_builtin", "is_favorite", "verified_voice_id", "verified_model", "updated_at"}
SOURCES = {"official_example", "historical_candidate", "user_custom", "imported", "voice_md"}
STATUSES = {"untested", "user_verified", "user_rejected"}


class TagLibrary:
    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        source = self.path if self.path.exists() else BUILTINS
        try:
            items = json.loads(source.read_text(encoding="utf-8"))
            if not isinstance(items, list): raise ValueError()
            if source != BUILTINS:
                builtins = {item["id"]: item for item in json.loads(BUILTINS.read_text(encoding="utf-8"))}
                for item in items:
                    original = builtins.get(item.get("id")) if isinstance(item, dict) and item.get("is_builtin") else None
                    if original and item.get("tag") == original["tag"]:
                        damaged = "\ufffd" in item.get("category", "")
                        item["display_name_zh"] = original["display_name_zh"]
                        if damaged: item["category"] = original["category"]
            return items
        except (OSError, ValueError):
            raise TTSError("情绪标签库读取失败。", 503) from None

    @staticmethod
    def validate(item):
        if not isinstance(item, dict) or set(item) - FIELDS: raise ValueError("未知或非法字段")
        required = ("id", "display_name_zh", "tag", "provider", "models", "enabled", "source", "verification_status", "category")
        if any(key not in item for key in required): raise ValueError("缺少必填字段")
        for key in ("id", "display_name_zh", "tag", "provider", "source", "verification_status", "category"):
            if not isinstance(item[key], str) or not item[key] or len(item[key]) > 120: raise ValueError("字段格式错误")
        for key in ("description", "semantic_id", "verified_voice_id", "verified_model", "updated_at"):
            if key in item and (not isinstance(item[key], str) or len(item[key]) > 300): raise ValueError("字段格式错误")
        if any(type(item.get(key, False)) is not bool for key in ("enabled", "is_builtin", "is_favorite")): raise ValueError("开关格式错误")
        if item["provider"] not in PRESETS or item["source"] not in SOURCES or item["verification_status"] not in STATUSES: raise ValueError("服务商、来源或验证状态无效")
        if not isinstance(item["models"], list) or not 1 <= len(item["models"]) <= 20 or any(not isinstance(v, str) or not 1 <= len(v) <= 120 for v in item["models"]): raise ValueError("模型列表无效")
        if item["verification_status"] != "untested" and (not item.get("verified_voice_id") or item.get("verified_model") not in item["models"]): raise ValueError("请填写验证时使用的模型和音色 ID。")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", item["id"]): raise ValueError("ID 无效")
        if item.get("semantic_id", "") not in {"", "LAUGH", "SIGH", "WHISPER", "THOUGHTFUL", "PLAYFUL", "SERIOUS"}: raise ValueError("语义 ID 无效")
        if not re.fullmatch(r"(?:\[[A-Za-z0-9 ,.!?'-]{1,80}\]|\([A-Za-z0-9 ,.!?'-]{1,80}\))", item["tag"]): raise ValueError("标签格式无效")
        return dict(item)

    def save(self, items):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix('.json.tmp')
        temp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(self.path)

    def modify(self, body):
        items = self.read()
        action = body.get("action")
        if action == "delete":
            item = next((v for v in items if v["id"] == body.get("id")), None)
            if not item or item.get("is_builtin"): raise TTSError("内置标签不能删除。")
            items.remove(item)
        elif action == "save":
            incoming = body.get("item")
            if not isinstance(incoming, dict): raise TTSError("标签数据无效。")
            old = next((v for v in items if v["id"] == incoming.get("id")), None)
            if old and old.get("is_builtin"):
                allowed = {"enabled", "verification_status", "verified_voice_id", "verified_model", "is_favorite"}
                incoming = {**old, **{k: v for k, v in incoming.items() if k in allowed}}
            else:
                incoming = {**incoming, "id": incoming.get("id") or uuid.uuid4().hex, "is_builtin": False, "source": old["source"] if old else "user_custom"}
            try: item = self.validate(incoming)
            except ValueError as exc: raise TTSError(str(exc)) from None
            if any(v["id"] != item["id"] and v["provider"] == item["provider"] and v["tag"] == item["tag"] and set(v["models"]) & set(item["models"]) for v in items): raise TTSError("相同服务商、模型和标签已存在。")
            items = [v for v in items if v["id"] != item["id"]] + [item]
        else: raise TTSError("未知标签操作。")
        self.save(items)
        return items

    def preview(self, payload, mode):
        if not isinstance(mode, str) or mode not in {"merge", "restore"} or not isinstance(payload, dict) or set(payload) != {"version", "tags"} or type(payload["version"]) is not int or payload["version"] != 1 or not isinstance(payload["tags"], list) or len(payload["tags"]) > 1000: raise TTSError("标签备份格式无效。")
        existing = self.read(); by_id = {v["id"]: v for v in existing}; out = []; counts = {"added": 0, "duplicate": 0, "conflict": 0, "invalid": 0}
        seen = set(); seen_identity = set()
        for value in payload["tags"]:
            try:
                item = self.validate(value)
                ident = (item["provider"], tuple(sorted(item["models"])), item["tag"])
                if item["id"] in seen: raise ValueError("重复 ID")
                seen.add(item["id"])
                old = by_id.get(item["id"])
                same = next((v for v in existing if v["provider"] == item["provider"] and v["tag"] == item["tag"] and set(v["models"]) & set(item["models"])), None)
                overlapping = any(p == item["provider"] and tag == item["tag"] and set(models) & set(item["models"]) for p, models, tag in seen_identity)
                if overlapping or old and (old["provider"], tuple(sorted(old["models"])), old["tag"]) != ident or same and same["id"] != item["id"]:
                    kind = "conflict"
                elif old: kind = "duplicate"
                else: kind = "added"
                seen_identity.add(ident)
                out.append({"kind": kind, "id": item["id"], "name": item["display_name_zh"], "item": item})
            except (ValueError, TypeError, KeyError):
                kind = "invalid"; out.append({"kind": kind, "name": "无效条目"})
            counts[kind] += 1
        token = hashlib.sha256(json.dumps([existing, payload, mode], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return {"counts": counts, "items": out, "token": token}

    def apply_import(self, payload, mode, token):
        preview = self.preview(payload, mode)
        if token != preview["token"]: raise TTSError("标签库已变化，请重新预览。", 409)
        items = self.read(); by_id = {v["id"]: v for v in items}
        for row in preview["items"]:
            if row["kind"] in {"invalid", "conflict"}: continue
            item = row["item"]; old = by_id.get(item["id"])
            if old and mode == "merge": continue
            if old and old.get("is_builtin"):
                item = {**old, **{k: item[k] for k in ("enabled", "verification_status", "verified_voice_id", "verified_model", "is_favorite", "category") if k in item}}
            elif mode == "merge":
                item = {**item, "enabled": False, "verification_status": "untested", "is_builtin": False, "source": "imported"}
                item.pop("verified_voice_id", None)
                item.pop("verified_model", None)
            else: item = {**item, "is_builtin": False, "source": item["source"] if item["source"] not in {"official_example", "historical_candidate"} else "imported"}
            by_id[item["id"]] = item
        self.save(list(by_id.values()))
        return preview["counts"]
