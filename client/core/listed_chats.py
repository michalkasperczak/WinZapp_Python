"""Which entries of the server's chat list are conversations WinZapp lists.

Statuses (@broadcast) go to the Status tab. Channels (@newsletter) appear
by default and can be hidden under Settings > Interface > Chats.
"""

_STATUS = "@broadcast"
_CHANNEL = "@newsletter"
DEFAULT_SHOW_CHANNELS = True


def channels_listed(settings) -> bool:
    """Use the profile's channel visibility or the default for an unset setting."""
    ui = settings.get("user_interface", {}) if isinstance(settings, dict) else {}
    return isinstance(ui, dict) and ui.get("show_channels_in_chat_list", DEFAULT_SHOW_CHANNELS) is True


def is_listed_chat(jid, show_channels: bool = DEFAULT_SHOW_CHANNELS) -> bool:
    if not isinstance(jid, str) or not jid or jid.endswith(_STATUS):
        return False
    return show_channels or not jid.endswith(_CHANNEL)
