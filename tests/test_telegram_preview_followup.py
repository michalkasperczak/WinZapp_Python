from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.keyboard_shortcuts import binding_for, conflicts
from core.shortcut_catalog import SHORTCUTS
from telegram.models import ChatKey, ChatPreview, message_from_td
from telegram.panel_auto_translation import automatic_candidates, translation_cache_key, translation_chat_setting
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_mentions import Mention, TelegramMentionsMixin, mention_entities, mention_query, move_mentions
from telegram.presentation import chat_preview_label, message_body, message_label
from tests.conftest import hidden_frame


@pytest.mark.parametrize("kind,details,spoken", [
    ("messagePoll", {"poll": {"question": {"text": "Tea or coffee?"}}}, "Poll: Tea or coffee?"),
    ("messageSticker", {"sticker": {"emoji": "🙂"}}, "sticker, 🙂"),
    ("messageCustomServiceAction", {"text": "Bot service message"}, "Bot service message"),
    ("messageForumTopicIsClosedToggled", {"is_closed": True}, "telegram_topic_closed"),
])
def test_previews_and_message_rows_share_content(kind, details, spoken):
    key = ChatKey("telegram", "test", 42)
    message = message_from_td({"id": 1, "chat_id": 42, "content": {"@type": kind, **details}}, "test")
    chat = ChatPreview(key, "Test", "", 0, 0, True, "chatTypePrivate", last_preview=message)
    i18n = SimpleNamespace(t=lambda key: "Poll: {name}" if key == "poll_row_question" else key)
    panel = SimpleNamespace(i18n=i18n, _service=None, main_window=SimpleNamespace(settings={}))
    assert message_body(panel, message, chat=chat) == spoken
    assert spoken in message_label(panel, chat, message)
    assert spoken in chat_preview_label(panel, chat)


def test_native_auto_selection_is_bounded_and_excludes_other_topics_and_outgoing_messages():
    key = ChatKey("telegram", "test", -100)
    chat = ChatPreview(key, "Test", "", 0, 0, True, "chatTypeSupergroup")
    message = message_from_td({"id": 1, "chat_id": -100, "content": {
        "@type": "messageText", "text": {"text": "Bonjour"},
    }}, "test")
    messages = [replace(message, message_id=n) for n in range(1, 21)]
    messages += [replace(message, is_outgoing=True), replace(message, key=replace(key, topic_id=2))]
    assert [row.message_id for row in automatic_candidates(chat, messages)] == list(range(20, 10, -1))
    assert automatic_candidates(replace(chat, kind="chatTypeSecret"), messages) == []
    assert translation_chat_setting(chat) == "test:-100"
    assert translation_cache_key(message, "en") != translation_cache_key(message, "pl")
    assert translation_cache_key(message, "pl") != translation_cache_key(replace(message, text="Salut"), "pl")


def test_mention_search_ignores_email_and_encodes_utf16_offsets_after_a_draft_edit():
    assert not mention_query("user@example")
    assert not mention_query("https://t.me/@alice")
    assert not mention_query("@alice\n")
    assert mention_query("Hello @Zo")[1] == "Zo"
    before = "🙂 @Zofia"
    after = "X " + before
    spans = move_mentions(before, after, (Mention(2, 8, 71),))
    assert mention_entities(after, spans) == [
        {"@type": "textEntity", "offset": 5, "length": 6,
         "type": {"@type": "textEntityTypeMentionName", "user_id": 71}}
    ]
    assert move_mentions(after, after.replace("Zofia", "Zo"), spans) == ()


@pytest.mark.parametrize("id, chord", [
    ("message_list.like", (2, 316)),
    ("telegram_list.pin_message", (2, 80)),
])
def test_new_shortcuts_have_no_conflict_in_active_scope(id, chord):
    shortcut = next(rule for rule in SHORTCUTS if rule.id == id)
    assert binding_for(shortcut, {}, str) == chord
    assert not conflicts(shortcut, chord, {}, SHORTCUTS, str)


@pytest.mark.parametrize("key, handler", [
    (wx.WXK_RETURN, "_pick_telegram_mention"),
    (wx.WXK_NUMPAD_ENTER, "_pick_telegram_mention"),
    (wx.WXK_ESCAPE, "_dismiss_telegram_mentions"),
])
def test_enter_and_escape_on_the_suggestions_reach_them(monkeypatch, key, handler):
    # A list box never gets these keys itself, so the panel's key hook must handle them.
    suggestions = object()
    panel = SimpleNamespace(_telegram_mentions=suggestions, _pick_telegram_mention=Mock(),
                            _dismiss_telegram_mentions=Mock(), _command_view=lambda focus: "messages")
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: suggestions))
    event = SimpleNamespace(GetKeyCode=lambda: key, GetModifiers=lambda: 0, Skip=Mock())
    TelegramCommandsMixin._telegram_key(panel, event)
    getattr(panel, handler).assert_called_once()
    event.Skip.assert_not_called()


def test_picking_a_suggestion_says_that_it_is_a_mention():
    key = ChatKey("telegram", "test", -100)
    composer = SimpleNamespace(GetRange=lambda start, end: "@ala"[start:end], Replace=Mock(), SetInsertionPoint=Mock(),
                               GetValue=lambda: "@ala_example ", SetFocus=Mock())
    panel = SimpleNamespace(
        _telegram_mentions=SimpleNamespace(GetSelection=lambda: 0),
        _mention_choices=[SimpleNamespace(mention="@ala_example", title="Ala Example", user_id=71)],
        _mention_marker=((key, 4, 4, "@ala", "ala"), False), _current_chat=SimpleNamespace(key=key),
        composer=composer, _mention_drafts={}, i18n=SimpleNamespace(t=lambda name: name + ": {name}"),
        main_window=SimpleNamespace(output=Mock()), _dismiss_telegram_mentions=Mock(),
        _refresh_mention_buttons=Mock())
    panel._set_mention_draft = lambda *args: TelegramMentionsMixin._set_mention_draft(panel, *args)
    TelegramMentionsMixin._pick_telegram_mention(panel)
    composer.Replace.assert_called_once_with(0, 4, "@ala_example ")
    assert panel._mention_drafts[key][1] == (Mention(0, 12, 71),)
    # The same name as the field and the "Remove mention" button.
    panel.main_window.output.assert_called_once_with("telegram_mention_added: ala_example", interrupt=False)


class MentionPanel(TelegramMentionsMixin):
    def __init__(self, parent):
        self.i18n = SimpleNamespace(t=lambda key: {"remove_mention": "Usuń wzmiankę o @{name}"}.get(key, key))
        self.messages_pane = parent
        self._current_chat = ChatPreview(ChatKey("telegram", "test", -100), "Group", "", 0, 0, True,
                                         "chatTypeBasicGroup")
        self._service = None
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.composer = wx.TextCtrl(parent, style=wx.TE_MULTILINE)
        self.composer.Bind(wx.EVT_TEXT, lambda event: self._update_telegram_mentions())
        self._writing_field = lambda: self.composer
        self._init_telegram_mentions(parent, sizer)
        parent.SetSizer(sizer)

    def labels(self):
        return [button.GetLabel() for button in self._mention_buttons.GetChildren()]


@pytest.fixture
def mention_panel(wx_app):
    frame = hidden_frame()
    try:
        yield MentionPanel(wx.Panel(frame))
    finally:
        frame.Destroy()


@pytest.mark.parametrize("text", ["Hi @Ann and @Bob ", "Hi 🙂\n@Ann and @Bob "])
def test_each_mention_has_a_button_that_takes_it_out_of_the_draft(mention_panel, text):
    panel = mention_panel
    key = panel._current_chat.key
    panel.composer.ChangeValue(text)
    ann, bob = text.index("@Ann"), text.index("@Bob")
    panel._set_mention_draft(key, text, (Mention(ann, ann + 4, 1), Mention(bob, bob + 4, 2)))
    assert panel.labels() == ["Usuń wzmiankę o @Ann", "Usuń wzmiankę o @Bob"]
    assert panel._mention_buttons.IsShown()
    panel._remove_telegram_mention(0)
    left = text.replace("@Ann ", "")
    assert panel.composer.GetValue() == left
    assert panel._mention_drafts[key] == (left, (Mention(left.index("@Bob"), left.index("@Bob") + 4, 2),))
    assert panel.labels() == ["Usuń wzmiankę o @Bob"]
    panel.composer.Clear()
    assert key not in panel._mention_drafts
    assert panel.labels() == [] and not panel._mention_buttons.IsShown()


def test_mention_buttons_follow_the_open_chat_and_keep_an_ampersand(mention_panel):
    panel = mention_panel
    group = panel._current_chat
    panel.composer.ChangeValue("@R&D ")
    panel._set_mention_draft(group.key, "@R&D ", (Mention(0, 4, 1),))
    assert panel.labels() == ["Usuń wzmiankę o @R&&D"]
    panel._current_chat = replace(group, key=ChatKey("telegram", "test", -200))
    panel._refresh_mention_buttons()
    assert panel.labels() == [] and not panel._mention_buttons.IsShown()
    panel._current_chat = group
    panel._refresh_mention_buttons()
    assert panel.labels() == ["Usuń wzmiankę o @R&&D"]


def test_a_mention_button_removes_its_mention_after_its_own_click(mention_panel, wx_app):
    panel = mention_panel
    key = panel._current_chat.key
    panel.composer.ChangeValue("Hi @Ann ")
    panel._set_mention_draft(key, "Hi @Ann ", (Mention(3, 7, 1),))
    button = panel._mention_buttons.GetChildren()[0]
    button.GetEventHandler().ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))
    assert panel.composer.GetValue() == "Hi @Ann "  # The button still exists while its click runs.
    wx_app.ProcessPendingEvents()
    assert panel.composer.GetValue() == "Hi "
    assert panel.labels() == []
