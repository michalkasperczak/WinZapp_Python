"""Builds WhatsApp's real ReactionsDialog from Telegram's list and checks what
a screen-reader user reads in it: each person with their reaction, then one
line per emoji for the people Telegram does not name. The dialog is never
shown: ShowModal is replaced to read the list it built."""

from types import SimpleNamespace

import pytest

from telegram.models import ChatKey, message_from_td
from telegram.panel_reactions import TelegramReactionsMixin
from telegram.reactions import OWN
from tests.conftest import hidden_frame
from ui.dialogs.reactions_dialog import ReactionsDialog

# Creates a REAL top-level wx dialog - see the wxgui marker in pytest.ini.
pytestmark = pytest.mark.wxgui

TEXTS = {
    "reactions_dialog_title": "Lista reakcji", "close": "Zamknij", "reacted_with_emoji": "{name}: {emoji}",
    "telegram_reactions_others": "Pozostałe osoby z reakcją {emoji}: {count}.",
    "unnamed_participant": "Członek bez nazwy",
}
NAMES = {2: "Anna", 3: "Bartek"}


class Panel(TelegramReactionsMixin):
    def __init__(self, frame):
        self.main_window = frame
        self.i18n = frame.i18n
        self._service = SimpleNamespace(member_name=lambda sender: NAMES.get(sender.get("user_id"), ""))


def test_the_list_reads_each_person_and_then_the_people_not_named(wx_app, monkeypatch):
    frame = hidden_frame()
    frame.i18n = SimpleNamespace(t=lambda key: TEXTS.get(key, key))
    frame.self_reference_label = lambda: "Ja"
    message = message_from_td({
        "id": 10, "chat_id": -500, "is_outgoing": True, "sender_id": {"@type": "messageSenderUser", "user_id": 1},
        "content": {"@type": "messageText", "text": {"text": "?"}},
        "interaction_info": {"reactions": {"reactions": [
            {"type": {"@type": "reactionTypeEmoji", "emoji": "👍"}, "total_count": 5},
            {"type": {"@type": "reactionTypeEmoji", "emoji": "❤️"}, "total_count": 1}]}},
    }, "account")
    assert message.key == ChatKey("telegram", "account", -500)
    read = []

    def show_modal(dialog):
        read.extend(dialog._list.GetItemText(index) for index in range(dialog._list.GetItemCount()))
        read.append(dialog._list.GetFirstSelected())
        return 0

    monkeypatch.setattr(ReactionsDialog, "ShowModal", show_modal)
    try:
        Panel(frame)._open_telegram_reactions(
            message, [(("user", 2), "👍"), (OWN, "👍"), (("user", 3), "❤️")])
    finally:
        frame.Destroy()
    assert read == ["Anna: 👍", "Ja: 👍", "Bartek: ❤️", "Pozostałe osoby z reakcją 👍: 3.", 0]
