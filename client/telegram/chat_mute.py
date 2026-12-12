"""Telegram mute state and the requests that change it.

TDLib keeps one ``chatNotificationSettings`` per chat. With
``use_default_mute_for`` the chat follows the default of its type (private
chats, groups or channels: ``scopeNotificationSettings``), otherwise its own
``mute_for``, the seconds left before it unmutes. TDLib sends
``updateChatNotificationSettings`` (or ``updateScopeNotificationSettings``)
again when that time runs out, so "mute_for > 0" is the state now.

Not tracked: in TDLib 1.8.71 a chat that uses the default may first follow
its community's settings (``communityFullInfo.notification_settings``, sent
in ``updateCommunityFullInfo``) before its type's default. Such a chat is
shown by its type's default here.
"""

from __future__ import annotations

from concurrent.futures import Future


PRIVATE_SCOPE = "notificationSettingsScopePrivateChats"
GROUP_SCOPE = "notificationSettingsScopeGroupChats"
CHANNEL_SCOPE = "notificationSettingsScopeChannelChats"
SCOPES = (PRIVATE_SCOPE, GROUP_SCOPE, CHANNEL_SCOPE)

# td_api.tl, setChatNotificationSettings: "If the chat is muted for more than
# 366 days, it is considered to be muted forever". TDLib turns this into the
# server's "forever"; the largest int32 is what Telegram apps send.
MUTE_FOREVER = 2**31 - 1

# Every field of chatNotificationSettings in TDLib 1.8.71, with the value that
# leaves it to the chat type's default. A request carries all of them, or
# TDLib would read a missing field as false/0 (for example: no sound).
_DEFAULT_SETTINGS = {
    "use_default_mute_for": True, "mute_for": 0,
    "use_default_sound": True, "sound_id": 0,
    "use_default_show_preview": True, "show_preview": False,
    "use_default_mute_stories": True, "mute_stories": False,
    "use_default_story_sound": True, "story_sound_id": 0,
    "use_default_show_story_poster": True, "show_story_poster": False,
    "use_default_disable_pinned_message_notifications": True, "disable_pinned_message_notifications": False,
    "use_default_disable_mention_notifications": True, "disable_mention_notifications": False,
}


def mute_seconds(preset):
    """WinZapp's mute presets use -1 for "always"."""
    return MUTE_FOREVER if preset == -1 else preset


def notification_scope(kind: str, is_channel: bool) -> str:
    if kind in ("chatTypePrivate", "chatTypeSecret"):
        return PRIVATE_SCOPE
    return CHANNEL_SCOPE if is_channel else GROUP_SCOPE


def _seconds(value) -> int:
    return value if type(value) is int else 0


def chat_is_muted(settings, scope_muted: bool) -> bool:
    """*settings*: a chat's chatNotificationSettings; *scope_muted*: whether
    the default of its chat type is muted now."""
    if not isinstance(settings, dict) or settings.get("use_default_mute_for", True):
        return scope_muted
    return _seconds(settings.get("mute_for")) > 0


def raw_chat_is_muted(raw: dict, is_channel: bool, muted_scopes) -> bool:
    kind = (raw.get("type") or {}).get("@type", "")
    return chat_is_muted(raw.get("notification_settings"), notification_scope(kind, is_channel) in muted_scopes)


def chat_mute_settings(current, mute_for: int, *, scope_muted: bool | None) -> dict:
    """The chat's own settings with only the mute changed.

    Muting always sets the chat's own time. Unmuting goes back to the chat
    type's default when that default is unmuted, as Telegram apps do, so no
    needless exception is left behind; when the default is muted, or not
    known yet, the chat is unmuted on its own (mute_for 0), or it would stay
    muted.
    """
    kept = {key: value for key, value in (current or {}).items() if not key.startswith("@")}
    settings = {**_DEFAULT_SETTINGS, **kept, "@type": "chatNotificationSettings"}
    if mute_for > 0:
        settings.update(use_default_mute_for=False, mute_for=mute_for)
    else:
        settings.update(use_default_mute_for=scope_muted is False, mute_for=0)
    return settings


class TelegramMuteServiceMixin:
    """The service's half: mute defaults per chat type, and the request.
    Uses the service's lock, chat directory, requests and _chats_changed."""

    def _store_scope_mute(self, scope, settings) -> bool:
        name = (scope or {}).get("@type")
        if name not in SCOPES or not isinstance(settings, dict):
            return False
        muted = _seconds(settings.get("mute_for")) > 0
        with self._lock:
            before = self._muted_scopes
            self._muted_scopes = before | {name} if muted else before - {name}
            self._known_scopes = self._known_scopes | {name}
            return self._muted_scopes != before

    def request_scope_mute(self) -> None:
        """TDLib also sends these as updates; ask so that the defaults are
        known even if one was sent before this session listened."""
        for scope in SCOPES:
            future = self.request({"@type": "getScopeNotificationSettings", "scope": {"@type": scope}})
            future.add_done_callback(lambda done, name=scope: self._scope_mute_result(name, done))

    def _scope_mute_result(self, scope, future: Future) -> None:
        if future.cancelled() or future.exception() is not None:
            return
        if self._store_scope_mute({"@type": scope}, future.result()):
            self._chats_changed()

    def set_chat_mute(self, key, mute_for: int) -> Future:
        """Mute *key*'s whole chat for *mute_for* seconds; 0 unmutes it."""
        self._check_account(key)
        with self._lock:
            raw = self._chats.get(key.chat_id) or {}
            kind = (raw.get("type") or {}).get("@type", "")
            scope = notification_scope(kind, self._is_channel(raw))
            scope_muted = scope in self._muted_scopes if scope in self._known_scopes else None
            settings = chat_mute_settings(raw.get("notification_settings"), mute_for, scope_muted=scope_muted)
        return self.chat_action(key, "setChatNotificationSettings", notification_settings=settings)
