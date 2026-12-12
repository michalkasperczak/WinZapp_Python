from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram.bot_buttons import BotButton, inline_buttons
from telegram.models import ChatKey, ChatPreview, MessagePreview, message_from_td
from telegram.panel_bot_buttons import TelegramBotButtonsMixin, available_bot_buttons
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_inline_bots import TelegramInlineBotsMixin, inline_query, inline_result_label
from telegram.panel_presence import TelegramPresenceMixin
from telegram.profiles import Profile
from telegram.requests import send_inline_result
from telegram.service import TelegramError
from tests.conftest import hidden_frame

KEY = ChatKey("telegram", "test", 500)


def bot_chat():
    return ChatPreview(KEY, "Example", "", 0, 0, True, "chatTypePrivate", is_bot=True)


def done(value):
    future = Future()
    future.set_result(value)
    return future


def test_every_inline_button_is_listed_and_search_buttons_start_a_query():
    switch = {"@type": "inlineKeyboardButtonTypeSwitchInline", "query": ".s ",
              "target_chat": {"@type": "targetChatCurrent"}}
    chosen = dict(switch, target_chat={"@type": "targetChatChosen"})
    rows = [[{"text": "Search track", "type": switch}, {"text": "Share", "type": chosen}],
            [{"text": "App", "type": {"@type": "inlineKeyboardButtonTypeWebApp", "url": "https://example.test/"}},
             {"text": "Off", "type": {"@type": "inlineKeyboardButtonTypeDisabled"}},
             {"text": "❌", "type": {"@type": "inlineKeyboardButtonTypeCallback", "data": "AQI="}}]]
    buttons = inline_buttons({"@type": "replyMarkupInlineKeyboard", "rows": rows})
    assert [(button.label, button.action) for button in buttons] == [
        ("Search track", "inline"), ("Share", "unsupported"), ("App", "unsupported"), ("❌", "callback")]
    assert buttons[0].value == ".s "
    message = MessagePreview(KEY, 10, "", 0, False, "messageText", True, bot_buttons=buttons)
    assert len(available_bot_buttons(message, can_copy=False, chat=bot_chat())) == 4
    # Where one cannot write, a search button has nowhere to go.
    assert [button.label for button in available_bot_buttons(message, can_copy=False)] == ["Share", "App", "❌"]


def test_suggested_replies_stay_when_no_button_can_run():
    message = MessagePreview(KEY, 10, "Aby połączyć, napisz Discord.", 0, False, "messageText", True,
                             bot_buttons=(BotButton("App", "unsupported", "x"),))
    assert [button.label for button in available_bot_buttons(message, False, chat=bot_chat())] == ["Discord", "App"]


def test_choosing_a_search_or_an_unsupported_button(monkeypatch):
    from telegram import panel_bot_buttons

    search, other = BotButton("Search track", "inline", ".s "), BotButton("App", "unsupported", "x")
    message = MessagePreview(KEY, 10, "", 0, False, "messageText", True, bot_buttons=(search, other))
    panel = SimpleNamespace(_service=Mock(), _selected_message=lambda: message, _properties_for=lambda m: {},
                            _current_chat=bot_chat(), i18n=SimpleNamespace(t=str), _start_inline_query=Mock(),
                            main_window=SimpleNamespace(output=Mock()))
    monkeypatch.setattr(panel_bot_buttons, "choose", lambda *args, **kwargs: [search])
    TelegramBotButtonsMixin._on_bot_buttons(panel)
    panel._start_inline_query.assert_called_once_with(message, ".s ")
    monkeypatch.setattr(panel_bot_buttons, "choose", lambda *args, **kwargs: [other])
    TelegramBotButtonsMixin._on_bot_buttons(panel)
    panel.main_window.output.assert_called_once_with("telegram_bot_button_unsupported")
    panel._service.message_action.assert_not_called()


def test_a_search_button_writes_the_bot_and_the_query_in_the_field():
    bot = Profile("Example", 5, username="ExampleBot")
    raw = {"id": 10, "chat_id": 500, "sender_id": {"@type": "messageSenderUser", "user_id": 7},
           "via_bot_user_id": 5, "content": {"@type": "messageText", "text": {"text": "Search options"}}}
    message = message_from_td(raw, "test")
    assert message.via_bot_id == 5
    panel = SimpleNamespace(_service=SimpleNamespace(user_identity={5: bot}.get), _inline_bot_ids={},
                            _paste_open_chat_text=Mock(return_value=True), i18n=SimpleNamespace(t=lambda k: k + " {bot}"),
                            main_window=SimpleNamespace(output=Mock()), _refuse_while_files_wait=lambda: False)
    TelegramInlineBotsMixin._start_inline_query(panel, message, ".s ")
    panel._paste_open_chat_text.assert_called_once_with(KEY, "@ExampleBot .s ", overwrite=True)
    assert panel._inline_bot_ids == {"examplebot": 5}
    panel.main_window.output.assert_called_once_with("telegram_inline_query_ready @ExampleBot", interrupt=False)


@pytest.mark.parametrize("text,query", [
    ("@ExampleBot example song", ("ExampleBot", "example song")),
    ("@gif ", ("gif", "")),
    ("@ExampleBot", None),
    ("hello @ExampleBot x", None),
])
def test_inline_query_is_a_bot_name_and_a_space_at_the_start(text, query):
    assert inline_query(text) == query


def test_results_are_read_by_what_they_are():
    assert inline_result_label({"@type": "inlineQueryResultAudio", "audio": {
        "title": "Example Song", "performer": "Example Artist"}}) == "Example Song, Example Artist"
    assert inline_result_label({"@type": "inlineQueryResultArticle", "title": "Album",
                                "description": "12 tracks"}) == "Album, 12 tracks"
    assert inline_result_label({"@type": "inlineQueryResultContact", "contact": {
        "first_name": "Ann", "last_name": "Lee", "phone_number": "123"}}) == "Ann Lee, 123"
    assert inline_result_label({"@type": "inlineQueryResultPhoto", "photo": {}}) == ""
    assert inline_result_label({"@type": "inlineQueryResultArticle", "title": "Example Song",
                                "description": "Artist: Example Artist\nAlbum: Example Album\n"}) == (
        "Example Song, Artist: Example Artist, Album: Example Album")


def test_the_chosen_result_is_sent_in_the_topic_and_as_a_reply():
    topic = ChatKey("telegram", "test", 500, topic_id=3)
    assert send_inline_result(topic, "77", "a1", reply_to=9) == {
        "@type": "sendInlineQueryResultMessage", "chat_id": 500,
        "topic_id": {"@type": "messageTopicForum", "forum_topic_id": 3},
        "query_id": "77", "result_id": "a1", "hide_via_bot": False,
        "reply_to": {"@type": "inputMessageReplyToMessage", "message_id": 9}}


class InlinePanel(TelegramInlineBotsMixin):
    def __init__(self, parent, service):
        self.i18n = SimpleNamespace(t=lambda key: key + " {count}" if key.endswith("available") else key)
        self.messages_pane = parent
        self.main_window = SimpleNamespace(output=Mock())
        self._current_chat = bot_chat()
        self._service = service
        self._sending = False
        self._reply_to = None
        for name in ("_set_status", "_stop_sending_activity", "_refresh_send_button", "_finish_send"):
            setattr(self, name, Mock())
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.composer = wx.TextCtrl(parent, style=wx.TE_MULTILINE)
        sizer.Add(self.composer)
        self._init_inline_bots(parent, sizer)
        parent.SetSizer(sizer)

    def IsShownOnScreen(self):
        return True

    def _after_operation(self, future, success, *, failed=None, valid=None, fallback=None):
        def finish(done):
            if valid is not None and not valid():
                return
            if done.exception() is None:
                success(done.result())
            elif fallback is not None:
                fallback()

        future.add_done_callback(finish)

    def search(self, text):
        self.composer.ChangeValue(text)
        self._update_inline_bot()
        self._inline_bot_timer.Stop()
        self._search_inline_bot(self._inline_bot_marker)


@pytest.fixture
def inline_panel(wx_app):
    frame = hidden_frame()
    service = Mock()
    try:
        yield InlinePanel(wx.Panel(frame), service), service
    finally:
        frame.Destroy()


def test_bot_results_appear_below_the_field_and_enter_sends_one(inline_panel):
    panel, service = inline_panel
    service.request.side_effect = lambda payload: done({
        "searchPublicChat": {"type": {"@type": "chatTypePrivate", "user_id": 5}},
        "getUser": {"type": {"@type": "userTypeBot", "is_inline": True}}}[payload["@type"]])
    service.chat_action.return_value = done({"inline_query_id": "77", "results": [
        {"@type": "inlineQueryResultAudio", "id": "a1",
         "audio": {"title": "Example Song", "performer": "Example Artist"}},
        {"@type": "inlineQueryResultPhoto", "id": "p1", "photo": {}}]})
    panel.search("@ExampleBot example")
    service.chat_action.assert_called_once_with(KEY, "getInlineQueryResults", bot_user_id=5, query="example",
                                                offset="")
    assert panel._inline_bot_list.GetStrings() == ["Example Song, Example Artist", "Photo 2"]
    assert panel._inline_bot_list.IsShown()
    panel.main_window.output.assert_called_once_with("telegram_inline_results_available 2", interrupt=False)
    assert panel._show_inline_results()
    panel._pick_inline_result()
    service.send_inline_result.assert_called_once_with(KEY, "77", "a1", reply_to=None)
    assert panel._sending and not panel._inline_bot_list.IsShown()


def test_a_person_named_at_the_start_is_not_asked_for_results(inline_panel):
    panel, service = inline_panel
    service.request.side_effect = lambda payload: done({
        "searchPublicChat": {"type": {"@type": "chatTypePrivate", "user_id": 9}},
        "getUser": {"type": {"@type": "userTypeRegular"}}}[payload["@type"]])
    panel.search("@annlee hello")
    panel.search("@annlee hello again")
    assert service.request.call_count == 2
    service.chat_action.assert_not_called()
    assert not panel._inline_bot_list.IsShown()


def failure(code=None):
    future = Future()
    future.set_exception(TelegramError("rejected", code=code))
    return future


def test_names_that_are_no_bot_are_looked_up_once(inline_panel):
    panel, service = inline_panel
    service.request.return_value = failure(400)
    panel.search("@all please read")
    panel.search("@all please read this")
    assert service.request.call_count == 1 and panel._inline_bot_ids == {"all": None}
    # A network failure is no answer, so the name is looked up again.
    service.request.return_value = failure()
    panel.search("@ExampleBot x")
    panel.search("@ExampleBot xy")
    assert service.request.call_count == 3 and "examplebot" not in panel._inline_bot_ids


def test_results_for_an_older_text_are_dropped(inline_panel):
    panel, service = inline_panel
    panel._inline_bot_ids["examplebot"] = 5
    pending = Future()
    service.chat_action.return_value = pending
    panel.search("@ExampleBot example")
    panel.composer.ChangeValue("@ExampleBot example song")
    pending.set_result({"inline_query_id": "1", "results": [{"@type": "inlineQueryResultArticle", "id": "a",
                                                            "title": "Old"}]})
    assert not panel._inline_bot_list.IsShown()
    panel.main_window.output.assert_not_called()


def test_a_failed_or_empty_search_is_announced_but_not_the_buttons_own_text(inline_panel):
    panel, service = inline_panel
    panel._inline_bot_ids["examplebot"] = 5
    service.chat_action.return_value = failure(502)
    panel.search("@ExampleBot example")
    panel.main_window.output.assert_called_once_with("telegram_inline_bot_failed", interrupt=False)
    panel.main_window.output.reset_mock()
    service.chat_action.return_value = done({"inline_query_id": "1", "results": []})
    panel._inline_bot_preset = "@ExampleBot .s "
    panel.search("@ExampleBot .s ")
    panel.main_window.output.assert_not_called()
    panel.search("@ExampleBot .s zzz")
    panel.main_window.output.assert_called_once_with("telegram_inline_no_results", interrupt=False)
    # Nor does a button's own text that the bot never answers.
    panel.main_window.output.reset_mock()
    service.chat_action.return_value = failure(502)
    panel.search("@ExampleBot .s ")
    panel.main_window.output.assert_not_called()


def test_results_of_a_new_bot_button_are_announced_again(inline_panel):
    panel, service = inline_panel
    panel._inline_bot_ids["examplebot"] = 5
    service.chat_action.return_value = done({"inline_query_id": "1", "results": [
        {"@type": "inlineQueryResultArticle", "id": "a", "title": "One"}]})
    panel.search("@ExampleBot example artist")
    panel.search("@ExampleBot example artist song")
    assert panel.main_window.output.call_count == 1
    panel._inline_bot_preset = "@ExampleBot .alb example artist"
    panel.search("@ExampleBot .alb example artist")
    assert panel.main_window.output.call_count == 2
    assert panel._inline_bot_list.GetAccessible().GetName(0) == (wx.ACC_OK, "telegram_inline_results_label")


@pytest.mark.parametrize("key,handler", [(wx.WXK_RETURN, "_pick_inline_result"),
                                         (wx.WXK_ESCAPE, "_dismiss_inline_bot")])
def test_enter_and_escape_in_the_results_reach_them(monkeypatch, key, handler):
    results = object()
    panel = SimpleNamespace(_inline_bot_list=results, _pick_inline_result=Mock(), _dismiss_inline_bot=Mock(),
                            _command_view=lambda focus: "messages")
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: results))
    event = SimpleNamespace(GetKeyCode=lambda: key, GetModifiers=lambda: 0, Skip=Mock())
    TelegramCommandsMixin._telegram_key(panel, event)
    getattr(panel, handler).assert_called_once()
    event.Skip.assert_not_called()


def test_down_arrow_moves_from_the_field_to_the_results():
    panel = SimpleNamespace(_telegram_mentions=SimpleNamespace(IsShown=lambda: False),
                            _show_inline_results=Mock(return_value=True), _run_action=Mock())
    event = SimpleNamespace(GetKeyCode=lambda: wx.WXK_DOWN, GetModifiers=lambda: 0, Skip=Mock())
    TelegramCommandsMixin._composer_key(panel, event)
    panel._show_inline_results.assert_called_once_with()
    event.Skip.assert_not_called()


def test_the_results_list_selects_its_first_result_when_tabbed_to(inline_panel):
    panel, _ = inline_panel
    panel._inline_bot_list.Set(["One", "Two"])
    panel._focus_inline_results(Mock())
    assert panel._inline_bot_list.GetSelection() == 0


def results_shown(panel, service):
    panel._inline_bot_ids["examplebot"] = 5
    service.chat_action.return_value = done({"inline_query_id": "77", "results": [
        {"@type": "inlineQueryResultArticle", "id": "a1", "title": "One"}]})
    panel.search("@ExampleBot one")
    assert panel._show_inline_results()


@pytest.mark.parametrize("change", ["chat", "text", "sending"])
def test_a_result_is_not_sent_into_another_chat_text_or_during_a_send(inline_panel, change):
    panel, service = inline_panel
    results_shown(panel, service)
    if change == "chat":
        panel._current_chat = ChatPreview(ChatKey("telegram", "test", 501), "Other", "", 0, 0, True, "chatTypePrivate")
    elif change == "text":
        panel.composer.ChangeValue("@ExampleBot one more")
    else:
        panel._sending = True
    panel._pick_inline_result()
    service.send_inline_result.assert_not_called()
    # While a message is still being sent, the results wait; otherwise they are out of date.
    assert panel._inline_bot_list.IsShown() == (change == "sending")


def test_escape_in_the_field_closes_the_results(monkeypatch):
    composer = object()
    panel = SimpleNamespace(composer=composer, _telegram_mentions=SimpleNamespace(IsShown=lambda: False),
                            _inline_bot_list=SimpleNamespace(IsShown=lambda: True), _dismiss_inline_bot=Mock(),
                            _command_view=lambda focus: "messages")
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: composer))
    event = SimpleNamespace(GetKeyCode=lambda: wx.WXK_ESCAPE, GetModifiers=lambda: 0, Skip=Mock())
    TelegramCommandsMixin._telegram_key(panel, event)
    panel._dismiss_inline_bot.assert_called_once_with()
    event.Skip.assert_not_called()


def test_closing_the_chat_closes_the_results():
    panel = Mock(_service=None)
    TelegramChatsMixin._close_current_chat(panel)
    panel._dismiss_inline_bot.assert_called_once_with()


@pytest.mark.parametrize("text,typing", [("@ExampleBot example", False), ("hello", True)])
def test_a_bot_search_is_not_sent_as_typing(inline_panel, text, typing):
    panel, _ = inline_panel
    panel._inline_bot_ids["examplebot"] = 5
    panel._update_telegram_mentions = Mock()
    panel._voice_pending = lambda: False
    panel._send_activity = Mock()
    panel.composer.ChangeValue(text)
    TelegramPresenceMixin._on_telegram_composer_changed(panel, Mock())
    panel._dismiss_inline_bot()
    assert panel._send_activity.called == typing
    assert panel._stop_sending_activity.called != typing


@pytest.mark.parametrize("overwrite", [True, False])
def test_a_search_button_replaces_the_field_and_a_paste_adds_to_it(overwrite):
    composer = Mock(IsShownOnScreen=lambda: True, IsEnabled=lambda: True, IsEditable=lambda: True)
    panel = SimpleNamespace(_current_chat=bot_chat(), _writing_field=lambda: composer)
    assert TelegramChatsMixin._paste_open_chat_text(panel, KEY, "@ExampleBot .s ", overwrite=overwrite)
    composer.SetFocus.assert_called_once_with()
    if overwrite:
        composer.SetValue.assert_called_once_with("@ExampleBot .s ")
        composer.SetInsertionPointEnd.assert_called_once_with()
        composer.WriteText.assert_not_called()
    else:
        composer.WriteText.assert_called_once_with("@ExampleBot .s ")
        composer.SetValue.assert_not_called()
