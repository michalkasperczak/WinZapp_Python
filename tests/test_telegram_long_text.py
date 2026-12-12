"""A text too long for one Telegram message goes in parts (as in Unigram), and
a message whose send failed says so, can be deleted and sent again."""

from concurrent.futures import Future
from dataclasses import replace
import random
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram.long_text import (CAPTION_LIMIT, TEXT_LIMIT, length_limit, send_in_order, sent_length, split_text,
                                utf16_units)
from telegram.models import SENDING_FAILED as FAILED, ChatKey, ChatPreview, MessagePreview, message_from_td
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_long_text import resend_kind
from telegram.panel_mentions import Mention, mention_entities
from telegram.panel_message_actions import TelegramMessageActionsMixin, message_delete_scopes
from telegram.panel_operations import TelegramOperationsMixin
from telegram.presentation import chat_preview_label, message_label
from tests.test_telegram_panel_commands import Panel as CommandsPanel
from tests.test_telegram_service import make_service

KEY = ChatKey("telegram", "test", 10)
PRIVATE = ChatPreview(KEY, "Ala", "", 0, 0, True, "chatTypePrivate")
SUPERGROUP = replace(PRIVATE, kind="chatTypeSupergroup")
NO_BREAK_SPACE, ZERO_WIDTH_JOINER, ACUTE, MAN = chr(0xA0), chr(0x200D), chr(0x301), chr(0x1F468)


def outgoing(text="Hello", **fields):
    return MessagePreview(KEY, 30, text, 0, True, "messageText", False, **fields)


def joined(parts):
    return [part.text for part in parts]


# --- Splitting ---------------------------------------------------------------

def test_a_text_that_fits_is_sent_as_it_is():
    entities = ({"@type": "textEntity", "offset": 0, "length": 3, "type": {}},)
    parts = split_text("  Ala ma kota  ", 4096, entities)
    assert [(part.text, part.entities, part.start) for part in parts] == [("  Ala ma kota  ", entities, 0)]


def test_the_limit_counts_utf16_units_and_is_inclusive():
    assert utf16_units("ab😀ł") == 5
    assert joined(split_text("a" * 10, 10)) == ["a" * 10]
    assert joined(split_text("a" * 8 + "😀", 10)) == ["a" * 8 + "😀"]
    assert joined(split_text("a" * 9 + "😀", 10)) == ["a" * 9, "😀"]
    assert joined(split_text("a" * 10 + " b", 10)) == ["a" * 10, "b"]


def test_the_cut_prefers_a_paragraph_then_a_line_then_a_sentence_then_a_word():
    first = "Pierwszy akapit, dość długi tekst"
    assert joined(split_text(f"{first}\n\nDrugi akapit, też tekst i dalej", 40)) == [first, "Drugi akapit, też tekst i dalej"]
    assert joined(split_text("Linia pierwsza i dalej\nDruga linia. Zdanie trzecie", 40)) == [
        "Linia pierwsza i dalej", "Druga linia. Zdanie trzecie"]
    assert joined(split_text("Zdanie pierwsze, długie. Zdanie drugie dłuższe", 40)) == [
        "Zdanie pierwsze, długie.", "Zdanie drugie dłuższe"]
    assert joined(split_text("Słowa bez kropki jedno po drugim ciągle tak", 20)) == [
        "Słowa bez kropki", "jedno po drugim", "ciągle tak"]


def test_a_pause_early_in_the_part_does_not_make_a_short_part():
    text = "Krótko.\n\n" + "słowo " * 20
    parts = split_text(text, 60)
    assert parts[0].text.startswith("Krótko.\n\nsłowo")
    assert all(utf16_units(part.text) <= 60 for part in parts)


def test_a_closing_quote_after_the_full_stop_still_ends_a_sentence():
    assert joined(split_text('Powiedział „idę.” Potem wyszedł z domu na', 30)) == [
        'Powiedział „idę.”', "Potem wyszedł z domu na"]


@pytest.mark.parametrize("cluster", [
    "\U0001F600", "\U0001F44D\U0001F3FD", "\U0001F468\u200d\U0001F469\u200d\U0001F467",
    "\U0001F1F5\U0001F1F1", "e\u0301", "1\ufe0f\u20e3",
])
def test_a_word_longer_than_a_part_is_never_cut_inside_a_character(cluster):
    text = cluster * 40
    parts = split_text(text, 20)
    assert len(parts) > 1 and "".join(joined(parts)) == text
    for part in parts:
        assert 0 < utf16_units(part.text) <= 20
        assert part.text.replace(cluster, "") == "", part.text


@pytest.mark.parametrize("text", [
    "a" + ACUTE * 9000,  # One letter with every mark there is room for.
    (MAN + ZERO_WIDTH_JOINER) * 3000 + MAN,  # One emoji sequence, joined without end.
], ids=["marks", "joined emoji"])
def test_one_endless_character_is_cut_where_it_must_be_rather_than_one_part_per_character(text):
    parts = split_text(text, 4096)
    assert len(parts) == 3
    assert "".join(joined(parts)) == text
    assert all(utf16_units(part.text) <= 4096 for part in parts)


def test_a_no_break_space_is_not_a_place_to_cut():
    text = f"Jedno dwa{NO_BREAK_SPACE}trzy cztery"
    assert joined(split_text(text, 13)) == ["Jedno", f"dwa{NO_BREAK_SPACE}trzy", "cztery"]


@pytest.mark.parametrize("text", [" " * 5000, "x" + " " * 5000, "\n" * 3 + "x" * 20 + "\n" * 9000],
                         ids=["spaces", "trailing spaces", "blank lines"])
def test_a_text_that_fits_once_trimmed_as_telegram_trims_it_is_one_part(text):
    assert joined(split_text(text, 20)) == [text]


def test_a_flag_pair_is_kept_together_after_an_odd_number_of_regional_letters():
    text = "🇵🇱" * 3
    parts = split_text(text, 6)
    assert joined(parts) == ["🇵🇱", "🇵🇱", "🇵🇱"]


def test_entities_are_not_cut_and_are_rebased_in_utf16_units():
    text = "Witaj @Jan Kowalski, " + "x" * 10 + " 😀 @Anna Nowak koniec"
    def entity(name, user):
        return {"@type": "textEntity", "offset": utf16_units(text[:text.index(name)]), "length": utf16_units(name),
                "type": {"@type": "textEntityTypeMentionName", "user_id": user}}
    mentions = (entity("@Jan Kowalski", 1), entity("@Anna Nowak", 2))
    parts = split_text(text, 30, mentions)
    assert joined(parts) == ["Witaj @Jan Kowalski,", "x" * 10 + " 😀 @Anna Nowak", "koniec"]
    assert parts[0].entities == ({**mentions[0], "offset": 6},)
    # The emoji before the mention takes two units.
    assert parts[1].entities == ({**mentions[1], "offset": 14},)
    assert parts[2].entities == ()
    assert [part.start for part in parts] == [0, text.index("x"), text.index("koniec")]


def test_a_hard_cut_backs_off_to_the_start_of_an_entity():
    text = "a" * 8 + "bbbb"
    mention = {"@type": "textEntity", "offset": 8, "length": 4, "type": {}}
    parts = split_text(text, 10, (mention,))
    assert joined(parts) == ["a" * 8, "bbbb"]
    assert parts[1].entities == ({**mention, "offset": 0},)


def test_random_texts_split_into_parts_within_the_limit_that_join_back():
    pieces = ["słowo", "zdanie.", "😀", "👍🏽", "\n", "\n\n", " ", "  ", "ąę", "x" * 30]
    generator = random.Random(7)
    for _ in range(200):
        text = "".join(generator.choice(pieces) for _ in range(generator.randrange(1, 120)))
        limit = generator.randrange(8, 80)
        parts = split_text(text, limit)
        for part in parts:
            assert sent_length(part.text) <= limit  # A text that fits once trimmed goes as it is.
            assert part.text.strip() or not text.strip()
            assert text[part.start:part.start + len(part.text)] == part.text
        if len(parts) > 1:
            assert "".join(text.split()) == "".join("".join(joined(parts)).split())


def test_the_limit_comes_from_tdlib_options_or_telegram_s_default():
    service, _, _ = make_service()
    assert length_limit(service) == 4096
    service.process({"@type": "updateOption", "name": "message_text_length_max",
                     "value": {"@type": "optionValueInteger", "value": "4000"}})
    service.process({"@type": "updateOption", "name": "message_caption_length_max",
                     "value": {"@type": "optionValueInteger", "value": 2048}})
    assert length_limit(service) == 4000
    assert length_limit(service, ("message_caption_length_max", 1024)) == 2048
    service.process({"@type": "updateOption", "name": "message_text_length_max",
                     "value": {"@type": "optionValueEmpty"}})
    assert length_limit(service) == 4096
    assert length_limit(Mock()) == 4096
    assert length_limit(None) == TEXT_LIMIT[1]


# --- Sending in order --------------------------------------------------------

def pending_message(message_id=1):
    return {"@type": "message", "id": message_id, "sending_state": {"@type": "messageSendingStatePending"}}


def test_each_step_starts_once_the_one_before_was_accepted():
    futures = [Future() for _ in range(3)]
    started, finished = [], []
    steps = [lambda index=index: started.append(index) or futures[index] for index in range(3)]
    send_in_order(steps, lambda count, error: finished.append((count, error)))
    assert started == [0]
    futures[0].set_result(pending_message())
    assert started == [0, 1]
    futures[1].set_result(pending_message())
    futures[2].set_result(pending_message())
    assert started == [0, 1, 2] and finished == [(3, None)]


def test_a_refused_step_stops_the_rest():
    for refusal in (lambda future: future.set_exception(RuntimeError("no")),
                    lambda future: future.set_result({"sending_state": {"@type": FAILED}})):
        futures = [Future() for _ in range(3)]
        started, finished = [], []
        send_in_order([lambda index=index: started.append(index) or futures[index] for index in range(3)],
                      lambda count, error: finished.append((count, error)))
        futures[0].set_result(pending_message())
        refusal(futures[1])
        assert started == [0, 1]
        assert finished[0][0] == 1 and finished[0][1] is not None


def test_thousands_of_steps_accepted_at_once_do_not_nest_one_call_per_step():
    def accepted_step():
        future = Future()
        future.set_result(pending_message())
        return future

    finished = []
    send_in_order([accepted_step] * 5000, lambda count, error: finished.append((count, error)))
    assert finished == [(5000, None)]


class FakeService:
    def __init__(self, limit=20):
        self.options = {"message_text_length_max": limit, "message_caption_length_max": limit}
        self.sent = []
        self.chat_action = Mock(side_effect=lambda *args, **kwargs: Future())
        self.fetched = Future()
        self.message_action = Mock(return_value=self.fetched)
        self.slow_mode_delay = Mock(return_value=0)

    def send_text(self, key, text, *, reply_to=None, entities=()):
        future = Future()
        self.sent.append(SimpleNamespace(key=key, text=text, reply_to=reply_to, entities=tuple(entities), future=future))
        return future

    def send_file(self, key, file, caption="", *, reply_to=None):
        future = Future()
        self.sent.append(SimpleNamespace(key=key, file=file.name, kind=file.kind, caption=caption, reply_to=reply_to,
                                         future=future))
        return future

    def accept_all(self):
        index = 0
        while index < len(self.sent):
            if not self.sent[index].future.done():
                self.sent[index].future.set_result(pending_message(index + 1))
            index += 1


class SendPanel(TelegramChatsMixin):
    def __init__(self, text, service):
        self._service = service
        self._current_chat = PRIVATE
        self._reply_to = 77
        self._sending = True
        self._drafts = {}
        self._mention_drafts = {}
        self.composer = Mock(GetValue=Mock(return_value=text))
        self.reply_status = Mock()
        labels = {"telegram_sending_in_parts": "parts {count}", "telegram_parts_not_all_sent": "sent {sent}/{count}",
                  "telegram_edit_too_long": "too long {count}/{limit}", "telegram_slow_mode_too_long": "slow {limit}",
                  "telegram_resend_wait": "wait {time}"}
        self.i18n = SimpleNamespace(t=lambda key: labels.get(key, key))
        self.main_window = SimpleNamespace(output=Mock(), i18n=self.i18n)
        for name in ("_refresh_send_button", "_set_status", "_refresh_action_buttons", "_schedule_history_refresh",
                     "_set_mention_draft"):
            setattr(self, name, Mock())


@pytest.fixture
def now(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))


def test_a_long_text_goes_in_parts_with_the_reply_on_the_first_and_the_field_emptied_at_the_end(now):
    text = "Pierwsza linia.\nDruga linia tekstu.\nI trzecia na koniec."
    service = FakeService()
    panel = SendPanel(text, service)
    panel._send_composer_text(KEY, text)
    panel.main_window.output.assert_called_once_with("parts 3")
    assert len(service.sent) == 1  # The next part waits until Telegram took this one.
    service.sent[0].future.set_result(pending_message())
    assert len(service.sent) == 2
    panel.composer.Clear.assert_not_called()
    service.accept_all()
    assert [(item.text, item.reply_to) for item in service.sent] == [
        ("Pierwsza linia.", 77), ("Druga linia tekstu.", None), ("I trzecia na koniec.", None)]
    panel.composer.Clear.assert_called_once_with()
    assert panel._reply_to is None and panel._sending is False


def test_a_text_that_fits_is_sent_as_before(now):
    service = FakeService(limit=4096)
    service.send_text = Mock(return_value=Future())
    panel = SendPanel("Hi", service)
    panel._send_composer_text(KEY, "Hi")
    service.send_text.assert_called_once_with(KEY, "Hi", reply_to=77)
    panel.main_window.output.assert_not_called()


def test_when_a_later_part_is_refused_only_the_unsent_rest_stays_in_the_field(now):
    text = "Pierwsza część.\nDruga część tu.\nTrzecia część."
    service = FakeService()
    panel = SendPanel(text, service)
    first, last = Mention(0, 8, 1), Mention(text.index("Trzecia"), text.index("Trzecia") + 7, 2)
    panel._mention_drafts[KEY] = (text, (first, last))
    panel._send_composer_text(KEY, text, mention_entities(text, (first, last)))
    assert service.sent[0].entities[0]["offset"] == 0
    service.sent[0].future.set_result(pending_message())
    service.sent[1].future.set_exception(RuntimeError("flood"))
    assert len(service.sent) == 2
    panel.composer.ChangeValue.assert_called_once_with("Druga część tu.\nTrzecia część.")
    # The mention still to send moves with the text left in the field.
    panel._set_mention_draft.assert_called_once_with(KEY, "Druga część tu.\nTrzecia część.", (Mention(16, 23, 2),))
    panel.composer.Clear.assert_not_called()
    assert panel._reply_to is None and panel._sending is False
    panel.main_window.output.assert_called_with("sent 1/3")


def test_after_leaving_the_chat_the_draft_keeps_only_the_unsent_rest(now):
    text = "Pierwsza część.\nDruga część tu."
    service = FakeService()
    panel = SendPanel(text, service)
    panel._send_composer_text(KEY, text)
    panel._current_chat = replace(PRIVATE, key=ChatKey("telegram", "test", 11))
    panel._drafts[KEY] = (text, 77)
    service.sent[0].future.set_result(pending_message())
    service.sent[1].future.set_exception(RuntimeError("flood"))
    assert panel._drafts[KEY] == ("Druga część tu.", None)
    panel.composer.ChangeValue.assert_not_called()


def test_a_refused_first_part_keeps_the_whole_text_and_the_reply(now):
    text = "Pierwsza część.\nDruga część tu."
    service = FakeService()
    panel = SendPanel(text, service)
    panel._send_composer_text(KEY, text)
    service.sent[0].future.set_exception(RuntimeError("no"))
    panel.composer.Clear.assert_not_called()
    panel.composer.ChangeValue.assert_not_called()
    assert panel._reply_to == 77
    panel._set_status.assert_called_with("telegram_action_failed")


def test_a_part_tdlib_returns_already_failed_is_not_left_beside_the_text_still_to_send(now):
    text = "Pierwsza część.\nDruga część tu."
    service = FakeService()
    panel = SendPanel(text, service)
    panel._send_composer_text(KEY, text)
    service.sent[0].future.set_result(pending_message())
    service.sent[1].future.set_result({"@type": "message", "id": 99, "sending_state": {"@type": FAILED}})
    service.chat_action.assert_called_once_with(KEY, "deleteMessages", message_ids=[99], revoke=False)
    panel.composer.ChangeValue.assert_called_once_with("Druga część tu.")
    panel.main_window.output.assert_called_with("sent 1/2")


def test_slow_mode_keeps_a_long_text_in_the_field_rather_than_send_it_in_parts(now, monkeypatch):
    monkeypatch.setattr(wx, "MessageBox", Mock())
    text = "Pierwsza linia.\nDruga linia tekstu."
    service = FakeService()
    service.slow_mode_delay.return_value = 30
    panel = SendPanel(text, service)
    panel._send_composer_text(KEY, text)
    assert service.sent == []
    assert wx.MessageBox.call_args.args[0] == "slow 20"
    assert panel._sending is False and panel._reply_to == 77
    panel.composer.Clear.assert_not_called()
    panel.composer.ChangeValue.assert_not_called()
    panel.main_window.output.assert_not_called()
    # A text that fits in one message goes as always.
    panel._send_composer_text(KEY, "Krótko")
    assert [item.text for item in service.sent] == ["Krótko"]
    service.slow_mode_delay.assert_called_with(KEY)


def test_an_edit_too_long_is_refused_and_the_field_comes_back_with_the_text(monkeypatch):
    shown = []
    answers = iter([(wx.ID_OK, "x" * 25), (wx.ID_OK, "x" * 20)])

    def dialog(parent, prompt, title, value, style):
        answer, typed = next(answers)
        shown.append(value)
        window = Mock(ShowModal=Mock(return_value=answer), GetValue=Mock(return_value=typed))
        context = Mock()
        context.__enter__ = Mock(return_value=window)
        context.__exit__ = Mock(return_value=False)
        return context

    monkeypatch.setattr(wx, "TextEntryDialog", dialog)
    monkeypatch.setattr(wx, "MessageBox", Mock())
    panel = SendPanel("", FakeService(limit=20))
    assert panel._ask_edited_text("Stary tekst") == "x" * 20
    assert shown == ["Stary tekst", "x" * 25]
    wx.MessageBox.assert_called_once()
    assert wx.MessageBox.call_args.args[0] == "too long 25/20"
    # Counted as Telegram counts it, once the ends are trimmed.
    answers = iter([(wx.ID_OK, " " + "x" * 20 + "\n\n")])
    assert panel._ask_edited_text("Stary tekst") == " " + "x" * 20 + "\n\n"
    # A caption has a limit of its own.
    panel._service.options["message_caption_length_max"] = 25
    answers = iter([(wx.ID_OK, "x" * 25)])
    assert panel._ask_edited_text("Stary tekst", CAPTION_LIMIT) == "x" * 25
    wx.MessageBox.assert_called_once()
    # Emptied is not cancelled: it takes a caption away.
    answers = iter([(wx.ID_OK, ""), (wx.ID_CANCEL, "x")])
    assert panel._ask_edited_text("Stary tekst") == ""
    assert panel._ask_edited_text("Stary tekst") is None


# --- Failed messages ----------------------------------------------------------

def test_a_failed_message_keeps_whether_tdlib_can_send_it_again():
    raw = {"id": 30, "chat_id": 10, "is_outgoing": True, "content": {"@type": "messageText", "text": {"text": "Hej"}},
           "sending_state": {"@type": FAILED, "can_retry": True, "error": {"code": 429}}}
    assert message_from_td(raw, "test").send_retry
    assert not message_from_td({**raw, "sending_state": {"@type": FAILED, "can_retry": False}}, "test").send_retry
    assert not message_from_td({**raw, "sending_state": {"@type": "messageSendingStatePending"}}, "test").send_retry


def test_a_failed_row_starts_with_not_sent_so_a_long_text_cannot_push_it_out():
    labels = {"status_failed": "Nie wysłano", "status_pending": "Oczekuje", "status_sent": "Wysłano"}
    i18n = SimpleNamespace(t=lambda key: labels.get(key, key))
    panel = SimpleNamespace(i18n=i18n, _service=None, main_window=SimpleNamespace(
        settings={}, i18n=i18n, self_reference_label=lambda: "Ty"))
    long_text = "słowo " * 200
    failed = message_label(panel, PRIVATE, outgoing(long_text, send_state=FAILED))
    assert failed.startswith("Nie wysłano, Ty: słowo")
    assert failed.count("Nie wysłano") == 1 and "Wysłano" not in failed.replace("Nie wysłano", "")
    pending = message_label(panel, PRIVATE, outgoing("Hej", send_state="messageSendingStatePending"))
    assert pending.endswith("Oczekuje") and not pending.startswith("Oczekuje")


def test_the_chat_list_also_says_not_sent_first():
    labels = {"status_failed": "Nie wysłano", "status_pending": "Oczekuje"}
    i18n = SimpleNamespace(t=lambda key: labels.get(key, key))
    panel = SimpleNamespace(i18n=i18n, _service=None, main_window=SimpleNamespace(
        settings={}, i18n=i18n, self_reference_label=lambda: "Ty"))
    failed = chat_preview_label(panel, replace(PRIVATE, last_preview=outgoing("słowo " * 200, send_state=FAILED)))
    assert failed.startswith("Nie wysłano, ") and failed.count("Nie wysłano") == 1
    pending = chat_preview_label(panel, replace(PRIVATE, last_preview=outgoing(
        "Hej", send_state="messageSendingStatePending")))
    assert pending.endswith("Oczekuje")


@pytest.mark.parametrize("chat", [PRIVATE, SUPERGROUP])
def test_a_failed_message_is_deleted_only_here_without_asking_about_everyone(chat):
    properties = {"can_be_deleted_only_for_self": True, "can_be_deleted_for_all_users": True}
    assert message_delete_scopes(chat, properties, outgoing(send_state=FAILED)) == (
        (False, "can_be_deleted_only_for_self", "delete_for_me"),)
    assert message_delete_scopes(chat, {}, outgoing(send_state=FAILED)) == ()
    # A sent message keeps its scopes.
    assert len(message_delete_scopes(PRIVATE, properties, outgoing())) == 2


class PropertiesPanel(TelegramMessageActionsMixin):
    def __init__(self):
        self._init_message_actions()
        self._service = SimpleNamespace(message_action=Mock(return_value=Future()))

    def IsBeingDeleted(self):
        return False


def test_a_failed_message_gets_its_properties_so_that_delete_is_offered(now):
    panel = PropertiesPanel()
    assert panel._request_message_properties(outgoing(send_state="messageSendingStatePending")) is None
    future = panel._request_message_properties(outgoing(send_state=FAILED))
    assert future is not None
    panel._service.message_action.assert_called_once_with(KEY, 30, "getMessageProperties")


def test_a_failed_message_is_sent_again_as_tdlib_resends_it_or_in_parts_when_it_was_too_long():
    assert resend_kind(outgoing("Hej", send_state=FAILED, send_retry=True), 20) == "resend"
    assert resend_kind(outgoing("Hej", send_state=FAILED), 20) == ""
    assert resend_kind(outgoing("x " * 20, send_state=FAILED), 20) == "parts"
    assert resend_kind(outgoing("x " * 20, send_state="messageSendingStatePending"), 20) == ""
    assert resend_kind(outgoing("Hej"), 20) == ""
    assert resend_kind(None, 20) == ""


class ResendPanel(SendPanel):
    def __init__(self, message, service):
        super().__init__("", service)
        self._message = message

        def after_operation(future, success, *, fallback=None, **options):
            def done(future):
                if future.exception() is None:
                    success(future.result())
                elif fallback is not None:
                    fallback()
            future.add_done_callback(done)

        self._after_operation = Mock(side_effect=after_operation)

    def _selected_message(self):
        return self._message

    def IsBeingDeleted(self):
        return False


def failed_raw(text="Hej", **fields):
    return {"@type": "message", "id": 30, "chat_id": 10, "is_outgoing": True,
            "content": {"@type": "messageText", "text": {"@type": "formattedText", "text": text, "entities": []}},
            "sending_state": {"@type": FAILED, "can_retry": True, "retry_after": 0}, **fields}


def test_resending_reads_the_message_again_then_uses_resendmessages(now):
    service = FakeService()
    panel = ResendPanel(outgoing("Hej", send_state=FAILED, send_retry=True), service)
    panel._resend_selected_message()
    service.message_action.assert_called_once_with(KEY, 30, "getMessage")
    service.chat_action.assert_not_called()
    service.fetched.set_result(failed_raw())
    service.chat_action.assert_called_once_with(KEY, "resendMessages", message_ids=[30], quote=None,
                                                paid_message_star_count=0)
    future = panel._after_operation.call_args.args[0]
    future.set_result({"messages": [pending_message()]})
    panel._set_status.assert_called_once_with("resend_started")
    assert not panel._resend_pending(panel._message)


def test_a_second_press_while_the_message_is_on_its_way_again_does_nothing(now):
    service = FakeService()
    message = outgoing("Hej", send_state=FAILED, send_retry=True)
    panel = ResendPanel(message, service)
    panel._resend_selected_message()
    panel._resend_selected_message()
    service.message_action.assert_called_once()
    assert panel._resend_pending(message)
    service.fetched.set_result(failed_raw())
    panel._resend_selected_message()
    service.chat_action.assert_called_once()  # Still only the first resendMessages, not yet answered.
    panel._after_operation.call_args.args[0].set_result({"messages": [None]})
    panel._set_status.assert_called_once_with("telegram_action_failed")
    assert not panel._resend_pending(message)


def test_a_message_that_went_meanwhile_is_not_sent_again(now):
    service = FakeService()
    panel = ResendPanel(outgoing("Hej", send_state=FAILED, send_retry=True), service)
    panel._resend_selected_message()
    service.fetched.set_result({**failed_raw(), "sending_state": {"@type": "messageSendingStatePending"}})
    service.chat_action.assert_not_called()
    panel._set_status.assert_not_called()
    assert not panel._resend_pending(panel._message)


def test_while_telegram_makes_the_sender_wait_the_wait_is_said(now):
    service = FakeService()
    panel = ResendPanel(outgoing("Hej", send_state=FAILED, send_retry=True), service)
    panel._resend_selected_message()
    service.fetched.set_result(failed_raw(sending_state={"@type": FAILED, "can_retry": True, "retry_after": 4.2}))
    service.chat_action.assert_not_called()
    panel.main_window.output.assert_called_once_with("wait 5 seconds")
    assert not panel._resend_pending(panel._message)


def test_a_failed_too_long_text_is_sent_again_in_parts_with_its_mentions_and_reply(now):
    service = FakeService(limit=20)
    text = "Pierwsza część. Druga @Jan i tekst."
    mention = {"@type": "textEntity", "offset": text.index("@Jan"), "length": 4,
               "type": {"@type": "textEntityTypeMentionName", "user_id": 5}}
    link = {"@type": "textEntity", "offset": 0, "length": 8, "type": {"@type": "textEntityTypeUrl"}}
    panel = ResendPanel(outgoing(text, send_state=FAILED), service)
    panel._resend_selected_message()
    raw = failed_raw(text, reply_to={"@type": "messageReplyToMessage", "chat_id": 10, "message_id": 55})
    raw["content"]["text"]["entities"] = [link, mention]
    service.fetched.set_result(raw)
    panel.main_window.output.assert_called_once_with("parts 2")
    service.chat_action.assert_not_called()
    service.accept_all()
    assert [(item.text, item.reply_to) for item in service.sent] == [
        ("Pierwsza część.", 55), ("Druga @Jan i tekst.", None)]
    assert service.sent[0].entities == () and service.sent[1].entities == ({**mention, "offset": 6},)
    service.chat_action.assert_called_once_with(KEY, "deleteMessages", message_ids=[30], revoke=False)
    panel._set_status.assert_called_once_with("resend_started")
    assert not panel._resend_pending(panel._message)


def test_a_failed_too_long_text_stays_when_a_part_is_refused(now):
    service = FakeService(limit=20)
    panel = ResendPanel(outgoing("Pierwsza część. Druga część tekstu.", send_state=FAILED), service)
    panel._resend_selected_message()
    service.fetched.set_result(failed_raw("Pierwsza część. Druga część tekstu."))
    service.sent[0].future.set_exception(RuntimeError("no"))
    service.chat_action.assert_not_called()
    panel._set_status.assert_called_once_with("telegram_action_failed")


def test_slow_mode_refuses_to_send_a_failed_too_long_text_in_parts(now, monkeypatch):
    monkeypatch.setattr(wx, "MessageBox", Mock())
    service = FakeService(limit=20)
    service.slow_mode_delay.return_value = 60
    panel = ResendPanel(outgoing("Pierwsza część. Druga część tekstu.", send_state=FAILED), service)
    panel._resend_selected_message()
    service.message_action.assert_not_called()
    assert wx.MessageBox.call_args.args[0] == "slow 20"
    # One that fits goes again as TDLib resends it, slow mode or not.
    panel._message = outgoing("Hej", send_state=FAILED, send_retry=True)
    panel._resend_selected_message()
    service.message_action.assert_called_once_with(KEY, 30, "getMessage")
    wx.MessageBox.assert_called_once()


def supergroup_service(status, slow_mode_delay=30, **info):
    service, _, _ = make_service()
    service.process({"@type": "updateSupergroup", "supergroup": {"id": 7, "is_channel": False,
                                                                  "status": {"@type": status}}})
    service.process({"@type": "updateNewChat", "chat": {
        "@type": "chat", "id": -1007, "title": "Grupa",
        "type": {"@type": "chatTypeSupergroup", "supergroup_id": 7, "is_channel": False},
        "positions": [{"list": {"@type": "chatListMain"}, "order": "5"}]}})
    service.process({"@type": "updateSupergroupFullInfo", "supergroup_id": 7,
                     "supergroup_full_info": {"slow_mode_delay": slow_mode_delay, **info}})
    return service, ChatKey("telegram", "account", -1007)


def test_the_service_knows_the_slow_mode_that_applies_to_this_user():
    service, key = supergroup_service("chatMemberStatusMember")
    assert service.slow_mode_delay(key) == 30
    assert service.slow_mode_delay(ChatKey("telegram", "account", 5)) == 0
    for status in ("chatMemberStatusAdministrator", "chatMemberStatusCreator"):
        service, key = supergroup_service(status)
        assert service.slow_mode_delay(key) == 0
    service, key = supergroup_service("chatMemberStatusMember", my_boost_count=2, unrestrict_boost_count=2)
    assert service.slow_mode_delay(key) == 0
    service, key = supergroup_service("chatMemberStatusMember", slow_mode_delay=0)
    assert service.slow_mode_delay(key) == 0


def test_the_message_menu_offers_delete_and_send_again_on_a_failed_message():
    panel = CommandsPanel()
    message = outgoing("Hej", send_state=FAILED, send_retry=True)
    panel._selected_message = lambda: message
    panel._properties_for = lambda selected: {"can_be_deleted_only_for_self": True}
    actions = {action.name: action for action in panel._actions("messages")}
    assert actions["delete_message"].enabled
    assert actions["resend_message"].enabled and actions["resend_message"].keys == ("messages.ID_CTRL_SHIFT_Y",)
    assert not actions["reply"].enabled and not actions["react"].enabled
    panel._selected_message = lambda: outgoing("Hej")
    assert not next(action for action in panel._actions("messages") if action.name == "resend_message").enabled
