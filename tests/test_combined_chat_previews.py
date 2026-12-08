from dataclasses import replace
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

import wx

from core.combined_chats import CombinedChat
from main_window.chat_list import _invalidate_combined_preview
from main_window.combined_chat_previews import CombinedChatPreviews
from telegram.models import ChatKey
from telegram.presentation import chat_label
from telegram.service_directory import TelegramDirectoryMixin
from ui.combined_chat_list import AccessibleCombinedChatList, CombinedChatList


def window_for_tests():
    return SimpleNamespace(account_id="test", settings={}, i18n=SimpleNamespace(t=str, language="pl"),
                           self_reference_label=lambda: "Ja", is_chat_locked=lambda jid: False,
                           is_chat_archived=lambda jid: False)


def test_whatsapp_combined_preview_reuses_the_native_result_and_refreshes_in_place_edits():
    window = window_for_tests()
    row = CombinedChat(ChatKey("whatsapp", "test", "example@s.whatsapp.net"), "Example", "Prywatne")
    message = {"key": {"id": "m"}, "messageType": "conversation", "message": {"conversation": "Pierwsza treść"}}
    chat = {"remoteJid": row.key.chat_id, "lastMessage": message, "t": 199}
    window.get_chat = Mock(return_value=chat)
    window._last_msg_preview = Mock(side_effect=lambda chat: chat["lastMessage"]["message"]["conversation"])
    previews = CombinedChatPreviews(window)
    previews.remember_whatsapp(chat, "Pierwsza\n treść")
    assert previews.text_for(row) == "Pierwsza treść"
    window._last_msg_preview.assert_not_called()
    message["message"]["conversation"] = "Po edycji"
    assert row.label(str, previews.text_for(row)) == "Example, Po edycji, Prywatne, WhatsApp"
    assert previews.text_for(row) == "Po edycji"
    assert window._last_msg_preview.call_count == 1
    window.combined_chats_panel = SimpleNamespace(sources=SimpleNamespace(previews=previews), schedule_refresh=Mock())
    _invalidate_combined_preview(window, row.key.chat_id)
    window.combined_chats_panel.schedule_refresh.assert_called_once_with()
    assert previews.text_for(row) == "Po edycji"
    assert window._last_msg_preview.call_count == 2
    window.is_chat_locked = lambda jid: True
    assert previews.text_for(row) == ""
    assert window._last_msg_preview.call_count == 2


class TelegramDirectory(TelegramDirectoryMixin):
    def __init__(self):
        self._lock = RLock()
        self.account_id = "test"
        self.authorization_state = "authorizationStateReady"
        self._init_directory()

    def _check_account(self, key):
        assert key.account_id == self.account_id


def test_telegram_preview_reuses_native_author_body_and_reparses_only_when_changed(monkeypatch):
    window = window_for_tests()
    service = TelegramDirectory()
    service._basic_groups[1] = {"is_active": True}
    service._store_user({"id": 2, "first_name": "Alicja", "type": {"@type": "userTypeRegular"}})
    service._chats[9] = {"id": 9, "title": "Grupa próbna", "positions": [{"order": "3", "list": {"@type": "chatListMain"}}],
                        "type": {"@type": "chatTypeBasicGroup", "basic_group_id": 1}, "last_message": {
                            "id": 10, "chat_id": 9, "sender_id": {"user_id": 2},
                            "content": {"@type": "messageText", "text": {"text": "Treść w grupie"}}}}
    panel = SimpleNamespace(main_window=window, _service=service, i18n=window.i18n)
    window.telegram_panel = panel
    key = ChatKey("telegram", "test", 9)
    row = CombinedChat(key, "Grupa próbna", "TG")
    native = chat_label(panel, service.chat(key))
    formatter = Mock(wraps=service._chat_preview)
    monkeypatch.setattr(service, "_chat_preview", formatter)
    previews = CombinedChatPreviews(window)
    snippet = previews.text_for(row)
    assert snippet == "Alicja: Treść w grupie" and native == "Grupa próbna " + snippet
    assert row.label(str, previews.text_for(row)).endswith(", Alicja: Treść w grupie, TG, Telegram")
    assert formatter.call_count == 1
    assert service._remember_last_message_edit({"@type": "updateMessageContent", "chat_id": 9, "message_id": 10,
                                               "new_content": {"@type": "messageText", "text": {"text": "Tekst poprawiony"}}})
    assert previews.text_for(row) == "Alicja: Tekst poprawiony"
    assert formatter.call_count == 2
    service._chats[9]["positions"] = []
    assert previews.text_for(row) == ""


def test_saved_remote_row_does_not_read_another_accounts_history():
    window = window_for_tests()
    row = CombinedChat(ChatKey("whatsapp", "other", "example@s.whatsapp.net"), "Example", "Inne", cached=True)
    assert CombinedChatPreviews(window).text_for(row) == ""


class RecordingList:
    replace_rows = CombinedChatList.replace_rows
    refresh_visible = CombinedChatList.refresh_visible
    OnGetItemText = CombinedChatList.OnGetItemText

    def __init__(self, preview):
        self._chats = ()
        self._painted = {}
        self._label_for = preview
        self.count = 0
        self.focus = -1
        self.selection = -1
        self.count_updates = []
        self.repaints = []
        self.control_redraws = 0
        self.freezes = 0

    def GetItemCount(self):
        return self.count

    def SetItemCount(self, count):
        self.count = count
        self.count_updates.append(count)

    def GetTopItem(self):
        return 0

    def GetCountPerPage(self):
        return 10

    def GetFocusedItem(self):
        return self.focus

    def GetFirstSelected(self):
        return self.selection

    def Focus(self, index):
        self.focus = index

    def Select(self, index):
        self.selection = index

    def HasFocus(self):
        return True

    def RefreshItem(self, index):
        self.repaints.append(index)

    def Refresh(self, *, eraseBackground):
        assert not eraseBackground
        self.control_redraws += 1

    def EnsureVisible(self, index):
        pass

    def Freeze(self):
        self.freezes += 1

    def Thaw(self):
        pass


def test_large_list_defers_formatting_and_exposes_a_named_offscreen_item():
    rows = [CombinedChat(ChatKey("telegram", "test", n), "Rozmowa", "TG") for n in range(1, 3001)]
    names = {chat.key: "Wiadomość testowa" for chat in rows}
    labels = Mock(side_effect=lambda chat: chat.label(str, names[chat.key]))
    control = RecordingList(labels)
    control.replace_rows(rows, rows[1].key)
    assert control.count_updates == [3000] and control.focus == 1
    labels.assert_not_called()
    control.refresh_visible()
    assert labels.call_count == 11
    control.repaints.clear()
    names[rows[1].key] = "Odświeżona wiadomość"
    control.refresh_visible()
    assert control.repaints == [1]
    control.replace_rows([rows[1], rows[0], *rows[2:]], rows[1].key)
    assert control.focus == 0 and control.GetFirstSelected() == 0 and control.count_updates == [3000]
    accessible = AccessibleCombinedChatList("Wszystkie rozmowy", control)
    assert accessible.GetChildCount() == (wx.ACC_OK, 3000)
    assert accessible.GetRole(3000) == (wx.ACC_OK, wx.ROLE_SYSTEM_LISTITEM)
    assert accessible.GetName(3000) == (wx.ACC_OK, "Rozmowa, Wiadomość testowa, TG, Telegram")


def test_native_refresh_repaints_only_changed_visible_rows_and_keeps_focus():
    rows = [CombinedChat(ChatKey("telegram", "test", n), f"Rozmowa {n}", "TG") for n in range(1, 21)]
    control = RecordingList(lambda chat: chat.label(lambda key: "Unread {count}"))
    control.replace_rows(rows, rows[1].key)
    control.refresh_visible()
    control.repaints.clear()
    outside = [*rows[:-1], replace(rows[-1], unread=1)]
    control.replace_rows(outside, rows[1].key)
    assert control.repaints == []
    assert control.control_redraws == 1 and control.freezes == 1
    inside = [outside[0], replace(outside[1], unread=1), *outside[2:]]
    control.replace_rows(inside, rows[1].key)
    assert control.repaints == [1]
    assert control.control_redraws == 1 and control.freezes == 1
    assert control.focus == 1 and control.GetFirstSelected() == 1
