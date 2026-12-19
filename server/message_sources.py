"""Recognize user-originated messages, including historical bridge records."""

_USER_ORIGINATED_SENDERS = frozenset({"sienna", "xinchao-bridge-cabin"})


def is_user_originated_sender(sender_id: object) -> bool:
    return str(sender_id or "") in _USER_ORIGINATED_SENDERS
