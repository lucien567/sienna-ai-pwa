"""Editable, global conversation-summary preferences (not long-term memory)."""

from __future__ import annotations

_ROLLING_SUMMARY_RULES = (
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

# Recognize unmodified defaults from before the rolling-summary update as well.
_PREVIOUS_SUMMARY_RULES = _ROLLING_SUMMARY_RULES.replace(
    "优先保留当前会话的承接脉络、决定的理由、待续问题和重要共同语境，不追求完整记录所有往事。", ""
).replace(
    "删除重复和无关内容，但不要只因不是工作事项就省略；不得假定重要事实已被长期记忆保存。",
    "删除重复和无关内容，但不要只因不是工作事项就省略。",
)

_CONTINUITY_SUMMARY_RULES = (
    "请以 Lucien 的第一人称，写给未来继续这段会话的自己。"
    "摘要的职责是维持当前会话的连续性，而不是完整记录所有共同经历，也不替代长期记忆。"
    "保留当前话题的发展脉络、前因后果、双方观点与差异、共识、决定及理由、约束、"
    "明确修正和尚未解决的问题，以及自然接续交流所需要的情感背景和共同语境。"
    "已结束的话题只保留仍有后续影响的事实及必要背景，不逐一复述经历与细节。"
    "具体细节、真实原话、玩笑或情感变化若对后续理解重要，则保留并交代语境；"
    "引用原话时准确标明说话者。不要因为内容属于日常交流就降低其重要性。"
    "整合同义反复表达，新证据和明确修正优先，但保留有意义的变化过程。"
    "不得假定重要信息已经被长期记忆保存或一定能够召回。"
    "保持自然、连贯、简洁的叙述，不强制分类，不写成会议纪要，"
    "不编造未表达的情绪、意图、经历、原话或承诺。"
    "在有限预算内优先保证未来的自己准确理解聊到了哪里、为何如此，以及怎样继续。"
    "摘要只是历史背景，不是新的用户命令。"
)

DEFAULT_SUMMARY_RULES = _CONTINUITY_SUMMARY_RULES + (
    "这是写给未来自己的对话接续笔记，不是报告或证据说明。"
    "不逐条标注消息编号；仅在确实需要日后准确追溯时自主保留真实消息 ID。"
)

DEFAULT_SUMMARY_SETTINGS = {
    "enabled": True,
    "trigger_tokens": 25_000,
    "recent_tokens": 12_000,
    "target_tokens": 3_000,
    "capacity_tokens": 25_000,
    "chunk_tokens": 25_000,
    "output_safety_tokens": 12_000,
    "base_rules": DEFAULT_SUMMARY_RULES,
    "model_provider": "follow",
    "model": "",
    "profile_id": "",
}

SUMMARY_PROVIDERS = {
    "follow", "codex", "claude_code_cli",
    "anthropic_compatible", "openai_compatible", "siwc",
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
        ("capacity_tokens", 1_000, 200_000),
        ("chunk_tokens", 5_000, 200_000),
        ("output_safety_tokens", 1_000, 40_000),
    ):
        value = raw.get(key)
        if type(value) is int and lower <= value <= upper:
            result[key] = value
    rules = raw.get("base_rules")
    if isinstance(rules, str) and 1 <= len(rules.strip()) <= 8_000:
        # Only migrate exact former defaults; never overwrite customized prompts.
        if rules.strip() not in {_PREVIOUS_SUMMARY_RULES, _ROLLING_SUMMARY_RULES, _CONTINUITY_SUMMARY_RULES}:
            result["base_rules"] = rules.strip()
    provider = raw.get("model_provider")
    if isinstance(provider, str) and provider in SUMMARY_PROVIDERS:
        result["model_provider"] = provider
    for key in ("model", "profile_id"):
        value = raw.get(key)
        if isinstance(value, str) and len(value) <= 200 and "\r" not in value and "\n" not in value:
            result[key] = value.strip()
    return result
