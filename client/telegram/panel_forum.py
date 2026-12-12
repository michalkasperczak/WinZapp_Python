"""Select and navigate topics in Telegram groups and bot conversations."""

from __future__ import annotations

from dataclasses import replace
import wx

from .forum_topics import FIRST_PAGE, forum_list_fields, forum_next_cursor, latest_topic_key, topic_activity
from .panel_dialogs import Choice, choose, restore_focus


_NEW_TOPIC = object()


class TelegramForumMixin:
    def _init_forum_view(self):
        self._topic_orders = {}
        self._topic_cursors = {}
        self._topic_step_pending = None
        self._topic_picker_request = None
        self._last_opened_topics = {}
        self._last_written_topics = {}

    def _forum_parent(self, chat):
        return replace(chat.key, topic_id=None) if chat and chat.is_forum else None

    def _invalidate_forum_topics(self, chat_id):
        for parent in tuple(self._topic_orders):
            if parent.chat_id == chat_id:
                self._topic_orders.pop(parent)
                self._topic_cursors.pop(parent, None)

    def _on_choose_topic(self):
        if self._current_chat is not None:
            self._open_topic_list(self._current_chat)

    def _open_topic_list(self, chat, *, after_open=None, target_valid=None, show_chat=None, prefer_current=True):
        service = self._service
        parent = self._forum_parent(chat)
        if service is None or parent is None or self._voice_pending():
            return
        request = self._topic_picker_request = object()
        focus = wx.Window.FindFocus()
        opened = self._current_chat
        generation = self._history_generation
        selected = self._selected_chat()
        anchor = selected.key if selected else None
        preferred = opened.key if prefer_current and self._forum_parent(opened) == parent else None
        latest = latest_topic_key(service.chat(parent) or chat)

        def valid():
            if self._topic_picker_request is not request or wx.Window.FindFocus() is not focus:
                return False
            if target_valid is not None:
                return target_valid() and not self._voice_pending()
            chosen = self._selected_chat()
            return (self.IsShownOnScreen() and self._history_generation == generation
                    and (chosen.key if chosen else None) == anchor and not self._voice_pending())

        def open_topic(topic, callback):
            if show_chat is not None:
                show_chat()
            self._open_chat_preview(topic, after_open=callback)

        def pick(topics, cursor, seen, selected_key):
            current_parent = service.chat(parent)
            choices = []
            if cursor != FIRST_PAGE and cursor not in seen:
                choices.append(Choice(None, self.i18n.t("telegram_older_topics")))
            if current_parent and current_parent.can_create_topic:
                choices.append(Choice(_NEW_TOPIC, self.i18n.t("telegram_new_topic")))
            candidates = dict.fromkeys((*topics, latest, preferred, self._last_opened_topics.get(parent)))
            previews = sorted((topic for key in candidates if key is not None and (topic := service.chat(key))),
                              key=topic_activity)
            for topic in previews:
                suffix = self.i18n.t("unread_messages" if topic.unread_count > 1 else "unread_message")
                label = f"{topic.topic_name}, {topic.unread_count} {suffix}" if topic.unread_count else topic.topic_name
                choices.append(Choice(topic.key, label))
            if not choices:
                self._set_status("telegram_no_topics")
                return
            label = self.i18n.t("telegram_forum_topics")
            result = choose(self, f"{label}, {chat.title}" if chat.title else label, label, choices,
                            results_first=True,
                            selected_value=selected_key or (previews[-1].key if previews else None))
            if not result or self._service is not service or not valid():
                return
            key = result[0]
            if key is None:
                def next_page(order, next_cursor, used):
                    first_new = next((item for item in order if item not in topics), None)
                    pick(order, next_cursor, used, first_new)

                self._load_forum_topics(parent, cursor, seen, next_page, valid)
            elif key is _NEW_TOPIC:
                self._create_topic(parent, valid, lambda topic: open_topic(topic, after_open or self._focus_composer))
            elif (topic := service.chat(key)) is not None:
                open_topic(topic, after_open or self._focus_opened_topic)

        def open_list(order, cursor, used):
            if latest is not None and service.chat(latest) is None:
                self._load_one_topic(latest, valid, lambda topic: pick(order, cursor, used, preferred),
                                     lambda: pick(order, cursor, used, preferred))
            else:
                pick(order, cursor, used, preferred)

        if (cached := self._topic_orders.get(parent)) is not None:
            cursor, seen = self._topic_cursors[parent]
            open_list(cached, cursor, seen)
        else:
            self._load_forum_topics(parent, FIRST_PAGE, frozenset(), open_list, valid)

    def _load_one_topic(self, key, valid, received, fallback):
        service = self._service
        parent = replace(key, topic_id=None)

        def found(raw):
            service.remember_forum_topics(parent, (raw,))
            topic = service.chat(key)
            if topic is None:
                fallback()
            else:
                received(topic)

        request = service.chat_action(parent, "getForumTopic", forum_topic_id=key.topic_id)
        self._after_operation(request, found, valid=valid, fallback=fallback)

    def _load_opened_topic(self, key):
        """Load the topic just opened, asking first how much of it is unread:
        TDLib tells nothing when that number changes."""
        generation = self._history_generation
        self._history_loading = True

        def load(topic=None):
            self._history_loading = False
            if topic is not None:
                self._current_chat = replace(self._current_chat, unread_count=topic.unread_count,
                                             last_read_inbox_id=topic.last_read_inbox_id,
                                             last_preview=topic.last_preview)
                self._unread_after = topic.last_read_inbox_id if topic.unread_count else None
                self._unread_hint = topic.unread_count
            self._load_history()

        self._load_one_topic(key, lambda: self._history_is_current(key, generation), load, load)

    def _focus_opened_topic(self):
        """Where its unread messages begin, else its newest one."""
        if not self._require_open_chat():
            return
        if not self._history_ready or self._history_loading:
            self._pending_message_jump = self._focus_opened_topic
            self.messages_list.SetFocus()
        elif self._unread_row is not None:
            self._focus_message_row(self._unread_row)
        else:
            self._focus_latest_message()

    def _jump_to_forum_topic(self, chat, after_open, *, composing=False, target_valid=None, show_chat=None):
        service = self._service
        parent = self._forum_parent(chat)
        if service is None or parent is None or self._voice_pending():
            return
        focus = wx.Window.FindFocus()
        token = self._topic_picker_request = object()
        key = latest_topic_key(service.chat(parent) or chat)
        if composing:
            key = self._last_written_topics.get(parent) or self._last_opened_topics.get(parent) or key

        def valid():
            return (self._topic_picker_request is token and wx.Window.FindFocus() is focus and not self._voice_pending()
                    and (target_valid() if target_valid is not None else self._selection_is("chats", parent)))

        def pick():
            self._open_topic_list(chat, after_open=after_open, show_chat=show_chat,
                                  target_valid=target_valid, prefer_current=False)

        def open_topic(topic):
            if composing and not topic.can_send:
                pick()
                return
            if show_chat is not None:
                show_chat()
            self._open_chat_preview(topic, after_open=after_open)

        if key is None:
            pick()
        elif (topic := service.chat(key)) is not None:
            open_topic(topic)
        else:
            self._load_one_topic(key, valid, open_topic, pick)

    def _remember_opened_topic(self, key):
        if key.topic_id is not None:
            self._last_opened_topics[replace(key, topic_id=None)] = key

    def _remember_written_topic(self, key):
        if key.topic_id is not None:
            self._last_written_topics[replace(key, topic_id=None)] = key

    def _create_topic(self, parent, valid, opened):
        service = self._service
        chat = service.chat(parent)
        if not (chat and chat.can_create_topic and valid()):
            return
        focus = wx.Window.FindFocus()
        with wx.TextEntryDialog(self, self.i18n.t("telegram_topic_name"),
                                self.i18n.t("telegram_new_topic")) as dialog:
            name = dialog.GetValue().strip() if dialog.ShowModal() == wx.ID_OK else ""
        restore_focus(focus)
        if not name or self._service is not service or not valid():
            return
        chat = service.chat(parent)
        if not (chat and chat.can_create_topic):
            self._set_status("telegram_action_failed")
            return
        if len(name) > 128:
            self._set_status("telegram_topic_name_too_long")
            return
        request = service.chat_action(parent, "createForumTopic", name=name, is_name_implicit=False,
                                      icon={"@type": "forumTopicIcon", "color": 0x6FB9F0, "custom_emoji_id": "0"})

        def created(info):
            keys = service.remember_forum_topics(parent, ({"info": info},))
            self._invalidate_forum_topics(parent.chat_id)
            if keys and (topic := service.chat(keys[0])) is not None:
                opened(topic)
            else:
                self._set_status("telegram_action_failed")

        self._after_operation(request, created, valid=valid)

    def _load_forum_topics(self, parent, cursor, seen, display, valid, *, fallback=None):
        service = self._service
        prior = () if cursor == FIRST_PAGE else self._topic_orders.get(parent, ())
        request = service.chat_action(parent, "getForumTopics", **forum_list_fields(cursor))

        def received(result):
            page = service.remember_forum_topics(parent, result.get("topics") or ())
            opened = self._current_chat
            active = (opened.key,) if self._forum_parent(opened) == parent and opened.key.topic_id else ()
            unique = dict.fromkeys((*prior, *page, *active))
            previews = [topic for key in unique if (topic := service.chat(key)) is not None]
            order = tuple(topic.key for topic in sorted(previews, key=topic_activity))
            self._topic_orders[parent] = order
            next_cursor = forum_next_cursor(result)
            used = seen | {cursor}
            self._topic_cursors[parent] = next_cursor, used
            display(order, next_cursor, used)

        self._after_operation(request, received, valid=valid, failed="telegram_no_topics", fallback=fallback)

    def _topic_neighbor(self, direction):
        current = self._current_chat
        parent = self._forum_parent(current)
        if parent is None or current.key.topic_id is None:
            return None, None
        order = self._topic_orders.get(parent)
        if order is None:
            return None, FIRST_PAGE
        if current.key in order:
            index = order.index(current.key) + direction
            stop = -1 if direction < 0 else len(order)
            for i in range(index, stop, direction):
                if self._service.chat(order[i]) is not None:
                    return order[i], None
            if direction > 0:
                return None, None
        cursor, seen = self._topic_cursors[parent]
        return None, cursor if cursor != FIRST_PAGE and cursor not in seen else None

    def _can_step_topic(self, direction):
        if self._service is None or self._voice_pending():
            return False
        target, cursor = self._topic_neighbor(direction)
        return target is not None or cursor is not None

    def _step_topic(self, direction):
        if not self._can_step_topic(direction):
            return
        current = self._current_chat.key
        parent = self._forum_parent(self._current_chat)
        service = self._service
        generation = self._history_generation
        target, cursor = self._topic_neighbor(direction)
        if target is not None:
            if (topic := service.chat(target)) is not None:
                self.main_window.output(self.i18n.t("telegram_topic_opened").format(name=topic.topic_name), interrupt=True)
                self._open_chat_preview(topic, after_open=self._focus_opened_topic)
            return
        pending = generation, parent, cursor
        if pending == self._topic_step_pending:
            return
        self._topic_step_pending = pending
        _, seen = self._topic_cursors.get(parent, (FIRST_PAGE, frozenset()))

        def valid():
            same_view = (self._history_generation == generation and self._group_selection_is("current", current)
                         and not self._voice_pending())
            if not same_view and self._topic_step_pending == pending:
                self._topic_step_pending = None
            return same_view

        def failed():
            self._topic_step_pending = None
            self._set_status("telegram_no_topics")

        def loaded(order, next_cursor, used):
            self._topic_step_pending = None
            if self._can_step_topic(direction):
                self._step_topic(direction)

        self._load_forum_topics(parent, cursor, seen, loaded, valid, fallback=failed)
