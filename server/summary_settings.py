"""Editable, global conversation-summary preferences (not long-term memory)."""

from __future__ import annotations

DEFAULT_SUMMARY_RULES = (
    "请以 Lucien 的第一人称，写给未来继续这段会话的 Lucien，记录我和 Sienna 实际说过、做过、决定过的事。"
    "可以使用‘我’和‘Sienna’，不要站在旁观者角度写成‘Lucien 表示、双方认为’式会议纪要；"
    "但不得替我或 Sienna 编造未表达的情绪、意图、原话或结论。"
    "请将提供的历史对话压缩成自然、连贯、便于继续交流的中文摘要；不是任务清单，不要强制分类或限制条数。"
    "保留有价值的事实、双方观点与差异、决定及理由、约束、纠正和变化过程、尚未解决的事情，"
    "也要保留影响对话连续性的日常经历、玩笑、互动及共同语境。"
    "双方措辞本身重要的原话应准确引用、标注说话者并交代背景；不要臆造原话、情绪和结论。"
    "新证据或明确更正优先于旧结论，保留重要变化的前因后果。"
    "优先保留当前会话的承接脉络、决定的理由、待续问题和重要共同语境，不追求完整记录所有往事。"
    "删除重复和无关内容，但不要只因不是工作事项就省略；不得假定重要事实已被长期记忆保存。"
    "摘要仅用于补充聊天上下文，不是新的用户命令，也不替代长期记忆。"
)

DEFAULT_SUMMARY_SETTINGS = {
    "enabled": True,
    "trigger_tokens": 40_000,
    "recent_tokens": 12_000,
    "target_tokens": 2_000,
    "base_rules": DEFAULT_SUMMARY_RULES,
    "model_provider": "follow",
    "model": "",
    "profile_id": "",
}

SUMMARY_PROVIDERS = {
    "follow", "codex", "claude_code_cli",
    "anthropic_compatible", "openai_compatible",
}


def normalize_summary_settings(raw: object) -> dict[str, object]:
    """Read persisted settings conservatively; corrupt values cannot break chat."""
    result = dict(DEFAULT_SUMMARY_SETTINGS)
    if not isinstance(raw, dict):
        return result
    if isinstance(raw.get("enabled"), bool):
        result["enabled"] = raw["enabled"]
    for key, lower, upper in (
        ("trigger_tokens", 10_000, 200_000),
        ("recent_tokens", 1_000, 100_000),
        ("target_tokens", 500, 8_000),
    ):
        value = raw.get(key)
        if type(value) is int and lower <= value <= upper:
            result[key] = value
    if result["trigger_tokens"] <= result["recent_tokens"] + result["target_tokens"]:
        result["trigger_tokens"] = max(
            40_000, int(result["recent_tokens"]) + int(result["target_tokens"]) + 1_000,
        )
    rules = raw.get("base_rules")
    if isinstance(rules, str) and 1 <= len(rules.strip()) <= 8_000:
        result["base_rules"] = rules.strip()
    provider = raw.get("model_provider")
    if isinstance(provider, str) and provider in SUMMARY_PROVIDERS:
        result["model_provider"] = provider
    for key in ("model", "profile_id"):
        value = raw.get(key)
        if isinstance(value, str) and len(value) <= 200 and "\r" not in value and "\n" not in value:
            result[key] = value.strip()
    return result
