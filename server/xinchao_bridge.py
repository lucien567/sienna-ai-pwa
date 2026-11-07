"""Host-side adapter for the upstream Xinchao Runtime Bridge webhook."""

from __future__ import annotations

import re
from dataclasses import dataclass


PROTOCOL = "xinchao-runtime-wake/1"
ALLOWED_REASONS = frozenset({
    "user_interaction",
    "user_note",
    "scheduled_interaction",
    "user_feedback",
    "self_signal",
})
_DELIVERY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{5,159}")
_REASON_LABEL = {
    "user_interaction": "互动",
    "user_note": "留话",
    "scheduled_interaction": "预约",
    "user_feedback": "反馈",
}
_USER_ORIGINATED_SENDERS = frozenset({"sienna", "xinchao-bridge-cabin"})


def is_user_originated_sender(sender_id: object) -> bool:
    return str(sender_id or "") in _USER_ORIGINATED_SENDERS


def bridge_display_text(reason: str, message: str) -> str:
    compact = " ".join(message.split())
    if reason == "self_signal":
        return f"【心潮】{compact}"
    return f"【小屋桥·{_REASON_LABEL[reason]}】{compact}"


@dataclass(frozen=True)
class BridgeEnvelope:
    delivery_id: str
    reason: str
    message: str

    @property
    def sender_id(self) -> str:
        return (
            "xinchao-bridge-self-signal"
            if self.reason == "self_signal"
            else "xinchao-bridge-cabin"
        )

    @property
    def model_text(self) -> str:
        return " ".join(self.message.split())

    @property
    def display_text(self) -> str:
        return bridge_display_text(self.reason, self.message)


def parse_bridge_envelope(
    payload: object,
    *,
    protocol_header: str,
    delivery_header: str,
) -> BridgeEnvelope:
    if protocol_header != PROTOCOL:
        raise ValueError("unsupported protocol")
    if not isinstance(payload, dict):
        raise ValueError("invalid envelope")
    if payload.get("protocol") != PROTOCOL:
        raise ValueError("unsupported protocol")

    delivery_value = payload.get("deliveryId")
    reason_value = payload.get("reason")
    message_value = payload.get("message")
    if not isinstance(delivery_value, str) or not isinstance(reason_value, str):
        raise ValueError("invalid envelope")
    if not isinstance(message_value, str):
        raise ValueError("invalid message")

    delivery_id = delivery_value.strip()
    if not _DELIVERY_ID.fullmatch(delivery_id) or delivery_id != delivery_header:
        raise ValueError("envelope mismatch")

    reason = reason_value.strip()
    if reason not in ALLOWED_REASONS:
        raise ValueError("unsupported reason")

    message = message_value.strip()
    if not message or len(message) > 4096:
        raise ValueError("invalid message")

    return BridgeEnvelope(delivery_id, reason, message)
