"""Decode the call records returned by Telegram without exposing protocol IDs."""

from __future__ import annotations

from dataclasses import dataclass, field

from core.call_log import TAB_ALL, TAB_ANSWERED, TAB_DECLINED, TAB_MISSED, TAB_ONGOING


_TAB_STATES = {
    TAB_MISSED: frozenset(("missed",)),
    TAB_DECLINED: frozenset(("declined", "declined_by_peer")),
    TAB_ANSWERED: frozenset(("answered", "made")),
    TAB_ONGOING: frozenset(("ongoing",)),
}


def missed_call_query(tab):
    return tab in (TAB_MISSED, TAB_DECLINED)


@dataclass(slots=True)
class CallHistoryPage:
    """The fetched history for one search, with a separate cursor for each query."""

    messages: dict = field(default_factory=dict)
    seen_offsets: set[str] = field(default_factory=set)
    next_offset: str | None = ""
    loaded: bool = False
    loading: bool = False
    failed: bool = False
    dirty: bool = False

    def accept(self, messages, offset, next_offset):
        if not offset:
            self.messages.clear()
            self.seen_offsets.clear()
        for message in messages:
            self.messages[(message.key.chat_id, message.message_id)] = message
        self.seen_offsets.add(offset)
        self.next_offset = next_offset if next_offset and next_offset not in self.seen_offsets else None
        self.loaded = True
        self.loading = self.failed = False

    def entries(self, tab):
        if tab == TAB_ALL:
            return self.messages.values()
        states = _TAB_STATES[tab]
        return (message for message in self.messages.values() if message.call.state in states)


@dataclass(frozen=True, slots=True)
class CallRecord:
    is_video: bool
    is_group: bool
    duration: int
    state: str


def call_record(content, outgoing):
    kind = content.get("@type")
    if kind not in ("messageCall", "messageGroupCall"):
        return None
    group = kind == "messageGroupCall"
    duration = max(0, content.get("duration") or 0)
    reason = (content.get("discard_reason") or {}).get("@type")
    if group and content.get("is_active"):
        state = "ongoing"
    elif content.get("was_missed") or reason == "callDiscardReasonMissed":
        state = "unanswered" if outgoing else "missed"
    elif reason == "callDiscardReasonDeclined":
        state = "declined_by_peer" if outgoing else "declined"
    elif reason == "callDiscardReasonDisconnected" and not duration:
        state = "failed"
    elif duration:
        state = "made" if outgoing else "answered"
    else:
        state = "unknown"
    return CallRecord(bool(content.get("is_video")), group, duration, state)


def call_history_request(offset="", *, missed=False):
    return {"@type": "searchCallMessages", "offset": offset, "limit": 50, "only_missed": missed}


def call_label(call, translate, format_duration):
    media = "video" if call.is_video else "voice"
    parts = [translate(f"call_log_{call.state}_{media}")]
    if call.is_group:
        parts.append(translate("telegram_call_group"))
    if call.duration:
        parts.append(format_duration(call.duration))
    return ", ".join(filter(None, parts))
