from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import wx

from core.keyboard_shortcuts import SECTION, binding_for
from core.shortcut_catalog import SHORTCUTS

from telegram import panel_forum
from telegram.forum_topics import FIRST_PAGE
from telegram.models import ChatKey, ChatPreview, message_from_td
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_action_catalog import TelegramActionCatalogMixin
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_dialogs import Choice, TelegramChoiceDialog
from telegram.panel_forum import TelegramForumMixin
from telegram.panel_history import TelegramHistoryMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.presentation import Row


class ForumPanel(TelegramForumMixin, TelegramOperationsMixin):
    def __init__(self):
        self.parent = ChatPreview(ChatKey("telegram", "local", 20), "Example bot", "", 0, 0, True,
                                  "chatTypePrivate", is_bot=True, is_forum=True)
        self.topics = [replace(self.parent, key=replace(self.parent.key, topic_id=i), topic_name=f"Topic {i}")
                       for i in (1, 2, 3)]
        self._init_forum_view()
        self._history_generation = 1
        self._current_chat = self.topics[1]
        self._selected_chat = lambda: self.parent
        self._voice_pending = lambda: False
        self._group_selection_is = lambda view, key: self._current_chat.key == key
        self._focus_opened_topic = Mock()
        self._open_chat_preview = Mock()
        self._set_status = Mock()
        self.i18n = SimpleNamespace(t=lambda key: "Opened {name}" if key == "telegram_topic_opened" else key)
        self.main_window = SimpleNamespace(output=Mock(), settings={})
        self._service = SimpleNamespace(chat={topic.key: topic for topic in self.topics}.get,
                                        chat_action=Mock(side_effect=lambda *a, **k: Future()),
                                        remember_forum_topics=lambda parent, topics: topics)

    def IsShownOnScreen(self):
        return True

    def IsBeingDeleted(self):
        return False


def test_topic_picker_uses_current_topic_labels_and_the_cached_list(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: None)
    picker = Mock(return_value=[])
    monkeypatch.setattr(panel_forum, "choose", picker)
    panel = ForumPanel()
    response = Future()
    panel._service.chat_action.side_effect = None
    panel._service.chat_action.return_value = response
    panel._open_topic_list(panel._current_chat)
    response.set_result({"topics": [topic.key for topic in panel.topics]})
    assert picker.call_args.kwargs == {"results_first": True, "selected_value": panel.topics[1].key}
    assert picker.call_args.args[1] == "telegram_forum_topics, Example bot"
    assert [choice.label for choice in picker.call_args.args[3]] == ["Topic 1", "Topic 2", "Topic 3"]
    panel._open_chat_preview.assert_not_called()
    picker.return_value = [panel.topics[2].key]
    panel._open_topic_list(panel._current_chat)
    panel._service.chat_action.assert_called_once()
    panel._open_chat_preview.assert_called_once_with(panel.topics[2], after_open=panel._focus_opened_topic)
    second_parent = replace(panel.parent.key, chat_id=21)
    panel._topic_orders[second_parent] = ()
    panel._invalidate_forum_topics(panel.parent.key.chat_id)
    assert list(panel._topic_orders) == [second_parent]


def test_empty_bot_topics_never_open_the_root_chat(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: None)
    panel = ForumPanel()
    panel._current_chat = None
    callback = Mock()
    panel._topic_orders[panel.parent.key] = ()
    panel._topic_cursors[panel.parent.key] = FIRST_PAGE, {FIRST_PAGE}
    panel._open_topic_list(panel.parent, after_open=callback)
    panel._set_status.assert_called_once_with("telegram_no_topics")
    panel._open_chat_preview.assert_not_called()
    callback.assert_not_called()
    panel._service.chat_action.assert_not_called()


def test_topic_creation_requires_choosing_new_and_confirming_a_name(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: None)
    panel = ForumPanel()
    parent = replace(panel.parent, can_create_topic=True)
    topic = panel.topics[-1]
    panel._service.chat = {parent.key: parent, topic.key: topic}.get
    panel._service.remember_forum_topics = Mock(return_value=[topic.key])
    panel._topic_orders[parent.key] = ()
    panel._topic_cursors[parent.key] = FIRST_PAGE, {FIRST_PAGE}
    callback = Mock()
    choose = Mock(side_effect=lambda *args, **kwargs: [args[3][-1].value])
    monkeypatch.setattr(panel_forum, "choose", choose)
    name_dialog = Mock(ShowModal=Mock(return_value=wx.ID_CANCEL), GetValue=lambda: " Example topic ")
    context = Mock()
    context.__enter__ = Mock(return_value=name_dialog)
    context.__exit__ = Mock()
    monkeypatch.setattr(wx, "TextEntryDialog", lambda *args: context)
    panel._open_topic_list(parent, after_open=callback)
    assert choose.call_args.args[3][-1].label == "telegram_new_topic"
    panel._service.chat_action.assert_not_called()
    panel._open_chat_preview.assert_not_called()
    name_dialog.ShowModal.return_value = wx.ID_OK
    created = Future()
    panel._service.chat_action.side_effect = None
    panel._service.chat_action.return_value = created
    panel._open_topic_list(parent, after_open=callback)
    panel._service.chat_action.assert_called_once_with(
        parent.key, "createForumTopic", name="Example topic", is_name_implicit=False,
        icon={"@type": "forumTopicIcon", "color": 0x6FB9F0, "custom_emoji_id": "0"})
    panel._open_chat_preview.assert_not_called()
    info = {"chat_id": parent.key.chat_id, "forum_topic_id": topic.key.topic_id}
    created.set_result(info)
    panel._service.remember_forum_topics.assert_called_once_with(parent.key, ({"info": info},))
    panel._open_chat_preview.assert_called_once_with(topic, after_open=callback)


def test_delayed_topic_picker_does_not_take_focus_back_after_user_moves(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    focus = object()
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: focus)
    picker = Mock()
    monkeypatch.setattr(panel_forum, "choose", picker)
    panel = ForumPanel()
    response = Future()
    panel._service.chat_action.side_effect = None
    panel._service.chat_action.return_value = response
    panel._open_topic_list(panel.parent)
    focus = object()
    response.set_result({"topics": [topic.key for topic in panel.topics]})
    picker.assert_not_called()
    panel._open_chat_preview.assert_not_called()


def test_topic_picker_orders_by_activity_highlights_latest_and_can_fetch_an_off_page_topic(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: None)
    panel = ForumPanel()
    latest = replace(panel.topics[0], last_activity=30)
    parent = replace(panel.parent, last_preview=message_from_td({
        "id": 20, "chat_id": 20, "date": 30,
        "topic_id": {"@type": "messageTopicForum", "forum_topic_id": latest.key.topic_id},
        "content": {"@type": "messageText", "text": {"text": "latest"}},
    }, "local"))
    other = replace(panel.topics[1], last_activity=20)
    known = {parent.key: parent, other.key: other}
    panel._service.chat = known.get
    panel._topic_orders[parent.key] = (other.key,)
    panel._topic_cursors[parent.key] = FIRST_PAGE, {FIRST_PAGE}
    response = Future()
    panel._service.chat_action.side_effect = None
    panel._service.chat_action.return_value = response
    panel._service.remember_forum_topics = lambda key, entries: known.update({latest.key: latest})
    picker = Mock(return_value=[])
    monkeypatch.setattr(panel_forum, "choose", picker)
    panel._open_topic_list(parent, prefer_current=False)
    picker.assert_not_called()
    panel._service.chat_action.assert_called_once_with(parent.key, "getForumTopic", forum_topic_id=latest.key.topic_id)
    response.set_result({"info": {}})
    assert [choice.value for choice in picker.call_args.args[3]] == [other.key, latest.key]
    assert picker.call_args.kwargs["selected_value"] == latest.key

    panel._remember_written_topic(other.key)
    compose = Mock()
    panel._jump_to_forum_topic(parent, compose, composing=True)
    panel._open_chat_preview.assert_called_once_with(other, after_open=compose)


def test_topic_steps_fetch_pages_when_opened_directly_and_stay_in_same_bot(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    panel = ForumPanel()
    initial, next_page = Future(), Future()
    panel._service.chat_action.side_effect = [initial, next_page]
    panel._step_topic(-1)
    panel._step_topic(-1)
    panel._service.chat_action.assert_called_once()
    initial.set_result({"topics": [panel.topics[2].key, panel.topics[1].key], "next_offset_forum_topic_id": 2})
    assert panel._service.chat_action.call_args.kwargs["offset_forum_topic_id"] == 2
    next_page.set_result({"topics": [panel.topics[0].key]})
    panel._open_chat_preview.assert_called_once_with(panel.topics[0], after_open=panel._focus_opened_topic)
    panel.main_window.output.assert_called_once_with("Opened Topic 1", interrupt=True)


def test_topic_step_ignores_response_after_switching_bot(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    panel = ForumPanel()
    response = Future()
    panel._service.chat_action.side_effect = [response]
    panel._step_topic(1)
    panel._history_generation += 1
    panel._current_chat = replace(panel.parent, key=replace(panel.parent.key, chat_id=21))
    response.set_result({"topics": [topic.key for topic in panel.topics]})
    panel._open_chat_preview.assert_not_called()
    assert not panel._topic_orders


def test_topic_shortcuts_dispatch_from_composer_and_appear_in_help():
    panel = ForumPanel()
    panel._topic_orders[panel.parent.key] = tuple(topic.key for topic in panel.topics)
    panel._topic_cursors[panel.parent.key] = FIRST_PAGE, {FIRST_PAGE}
    actions = TelegramActionCatalogMixin._forum_actions(panel, panel._current_chat)
    panel._actions = lambda view: actions
    panel._action_bindings = lambda action: TelegramCommandsMixin._action_bindings(panel, action)
    panel._action_shortcut_names = lambda action: TelegramCommandsMixin._action_shortcut_names(panel, action)
    panel._action_label = lambda action: TelegramCommandsMixin._action_label(panel, action)
    panel._action_label_with_shortcut = lambda action: TelegramCommandsMixin._action_label_with_shortcut(panel, action)
    panel._forget_offers = lambda: None  # The AI items' settings (panel_ai_media.py).
    topic_picker = (wx.ACCEL_CTRL | wx.ACCEL_ALT, wx.WXK_PAGEDOWN)
    keys = (topic_picker, (wx.ACCEL_CTRL, wx.WXK_PAGEUP), (wx.ACCEL_CTRL, wx.WXK_PAGEDOWN))
    for action, chord in zip(actions, keys, strict=True):
        assert TelegramCommandsMixin._find_action_for_key(panel, "messages", chord, in_composer=True) == action.name
        assert any(action.label in line for line in TelegramCommandsMixin.telegram_help_lines(panel, "messages"))
    picker = actions[0]
    assert picker.context and picker.enabled
    assert [shortcut.id for shortcut in SHORTCUTS
            if binding_for(shortcut, {}, panel.i18n.t) == topic_picker] == list(picker.keys)
    panel._open_topic_list = Mock()
    TelegramCommandsMixin._run_action(panel, "messages", "forum_topics")
    panel._open_topic_list.assert_called_once_with(panel._current_chat)
    TelegramCommandsMixin._run_action(panel, "messages", "previous_topic")
    panel._open_chat_preview.assert_called_once_with(panel.topics[0], after_open=panel._focus_opened_topic)


def test_topic_picker_respects_capability_voice_and_configured_binding():
    panel = ForumPanel()
    panel._actions = lambda view: TelegramActionCatalogMixin._forum_actions(panel, panel._current_chat)
    panel._action_bindings = lambda action: TelegramCommandsMixin._action_bindings(panel, action)
    panel._open_topic_list = Mock()
    topic = panel._current_chat
    default = (wx.ACCEL_CTRL | wx.ACCEL_ALT, wx.WXK_PAGEDOWN)
    for chat, pending in ((replace(topic, is_forum=False), False), (topic, True), (None, False)):
        panel._current_chat = chat
        panel._voice_pending = lambda: pending
        assert not panel._actions("messages")[0].enabled
        assert TelegramCommandsMixin._find_action_for_key(panel, "messages", default, in_message_list=True) is None
        TelegramCommandsMixin._run_action(panel, "messages", "forum_topics")
    panel._open_topic_list.assert_not_called()
    panel._current_chat = topic
    panel._voice_pending = lambda: False
    custom = (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, wx.WXK_F11)
    panel.main_window.settings[SECTION] = {"telegram_list.forum_topics": list(custom)}
    assert TelegramCommandsMixin._find_action_for_key(panel, "messages", default, in_composer=True) is None
    assert TelegramCommandsMixin._find_action_for_key(panel, "messages", custom, in_composer=True) == "forum_topics"


def test_choice_focus_remembers_topic_and_enter_opens_only_from_results():
    results = Mock()
    results.GetSelection.return_value = -1
    dialog = SimpleNamespace(choices=[Choice(1, "First"), Choice(2, "Current")], _visible=[],
                             multiple=False, results=results, search=Mock(), _refresh_ok=Mock(), _accept=Mock())
    dialog.search.GetValue.return_value = ""
    TelegramChoiceDialog._refill(dialog, selected_value=2)
    results.SetSelection.assert_called_once_with(1)
    TelegramChoiceDialog._focus_initial_control(dialog, True)
    results.SetFocus.assert_called_once()
    event = Mock(GetKeyCode=lambda: wx.WXK_RETURN, GetModifiers=lambda: 0)
    TelegramChoiceDialog._result_key(dialog, event)
    dialog._accept.assert_called_once_with(event)
    arrow = Mock(GetKeyCode=lambda: wx.WXK_DOWN, GetModifiers=lambda: 0)
    TelegramChoiceDialog._result_key(dialog, arrow)
    arrow.Skip.assert_called_once()


def test_other_bot_preview_and_delayed_focus_do_not_enter_current_history():
    raw = {"id": 12, "chat_id": 23, "content": {"@type": "messageText", "text": {"text": "Other bot"}}}
    foreign = message_from_td(raw, "local")
    key = replace(foreign.key, chat_id=20)
    jump = Mock()
    panel = SimpleNamespace(account_id="local", _current_chat=SimpleNamespace(key=key, last_preview=foreign),
                            _history_is_current=lambda *args: True, _history_ready=False, _history_dirty=False,
                            _removed_message_ids=set(), _messages=[], _refresh_messages=Mock(), _status_key="",
                            _read_chat_on_open=Mock(), _gap_before=lambda page: 0, _load_unread_ahead=Mock(),
                            _read_loaded_arrival=Mock(), _history_at_latest=True,
                            _pending_message_jump=jump, messages_list=Mock(HasFocus=lambda: False),
                            IsShownOnScreen=lambda: True)
    panel._history_page = lambda future, key: TelegramHistoryMixin._history_page(panel, future, key)
    history = Future()
    history.set_result({"messages": [raw]})
    TelegramHistoryMixin._apply_history(panel, key, 1, history)
    assert panel._messages == []
    jump.assert_not_called()
    panel._message_rows = [Row((foreign.key, foreign.message_id), "Foreign", foreign)]
    assert TelegramChatsMixin._message_at(panel, 0) is None
