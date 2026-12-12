"""Who reacted on Telegram, as in WhatsApp: the Reactions button under the
focused message and its list, Alt+Shift+E, the news of a reaction to one of
your messages, and marking those reactions read."""

from __future__ import annotations

import logging
from dataclasses import replace

from .models import ChatKey
from .panel_action_catalog import Action
from .presentation import message_reaction_parts, own_label, reactor_name
from .reaction_notice import announce_reactions
from .reactions import (UnreadReactionTracker, added_pairs, button_label, dialog_contents, reactions_left_unread,
                        recent_pairs, recent_reactions_text, unlisted_counts)

#: getMessageAddedReactions pages read for one list, up to 100 reactions each.
ADDED_REACTION_PAGES = 5


class TelegramReactors:
    """What ReactionsDialog asks of WhatsApp's conversation panel. Your own
    entries already carry the word for you, so the sentinel matches nothing."""

    _SELF_REACTOR_KEY = object()

    def __init__(self, names):
        self._names = names

    def _get_participant_name(self, key):
        return self._names.get(key, "")


def reactions_listable(chat, message) -> bool:
    """A channel's reactions are anonymous, and tags in Saved Messages are
    nobody's reactions."""
    return bool(chat is not None and message is not None and message.reactions and not chat.is_channel
                and not message.reaction_tags and message.message_id > 0)


def read_chat_reactions(service, key):
    """Clear the chat's "new reaction" marks, as Telegram's Mark as read does."""
    if not reactions_left_unread(service, key):
        return None
    if key.topic_id:
        return service.chat_action(key, "readAllForumTopicReactions", forum_topic_id=key.topic_id)
    return service.chat_action(key, "readAllChatReactions")


class TelegramReactionsMixin:
    def _init_reactions(self):
        self._unread_reaction_tracker = UnreadReactionTracker()
        #: ((chat key, message id), request) of the list on its way, so Enter
        #: pressed again meanwhile does not open it twice.
        self._reactions_loading = None

    def _reaction_actions(self, selected):
        chat = self._current_chat
        return (
            # Under the list, among the focused message's controls; its label
            # says who reacted (_reactions_button_label), as WhatsApp's does.
            Action("reactions", "reactions_dialog_title", "_show_telegram_reactions",
                   bool(self._service) and reactions_listable(chat, selected), button=True),
            Action("recent_reactions", "recent_reactions", "_speak_recent_telegram_reactions",
                   chat is not None, ("messages.ID_ALT_SHIFT_E",), context=False),
        )

    def _reactions_button_label(self):
        message = self._selected_message()
        if message is None or not message.reactions:
            return self.i18n.t("reactions_label")
        return button_label(message_reaction_parts(self, message), self.i18n.t).replace("&", "&&")

    def _show_telegram_reactions(self):
        service, chat, message = self._service, self._current_chat, self._selected_message()
        if service is None or not reactions_listable(chat, message):
            return
        if message.can_list_reactions:
            loading = self._reactions_loading
            if loading is not None and loading[0] == (message.key, message.message_id) and not loading[1].done():
                return
            self._load_added_reactions(service, message)
        else:
            self._open_telegram_reactions(message, recent_pairs(message, getattr(service, "own_user_id", None)))

    def _load_added_reactions(self, service, message, pairs=(), offset="", page=1):
        own_user_id = getattr(service, "own_user_id", None)
        future = service.message_action(message.key, message.message_id, "getMessageAddedReactions",
                                        reaction_type=None, offset=offset, limit=100)
        self._reactions_loading = (message.key, message.message_id), future

        def loaded(result):
            found = [*pairs, *added_pairs(result.get("reactions"), own_user_id)]
            following = result.get("next_offset") or ""
            if following and following != offset and page < ADDED_REACTION_PAGES:
                self._load_added_reactions(service, message, found, following, page + 1)
            else:
                self._open_telegram_reactions(message, found or recent_pairs(message, own_user_id))

        def failed():
            self._open_telegram_reactions(message, list(pairs) or recent_pairs(message, own_user_id))

        self._after_operation(future, loaded, fallback=failed,
                              valid=lambda: self._selection_is("messages", message.key, message.message_id))

    def _open_telegram_reactions(self, message, pairs):
        from ui.dialogs.reactions_dialog import ReactionsDialog

        service = self._service
        pairs = list(dict.fromkeys(pairs))
        names, reactions, more = dialog_contents(
            pairs, unlisted_counts(message, pairs), lambda key: reactor_name(service, key),
            own_label(self.main_window), self.i18n.t)
        if not reactions and not more:
            return
        dialog = ReactionsDialog(self.main_window, TelegramReactors(names), reactions, more_lines=more)
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()

    def _speak_recent_telegram_reactions(self):
        chat, service = self._current_chat, self._service
        if chat is None:
            return
        text = recent_reactions_text(
            self._messages, getattr(service, "own_user_id", None), lambda key: reactor_name(service, key),
            own_label(self.main_window), self.i18n.t)
        self.main_window.output(text, interrupt=True)

    def _reaction_row_focused(self, message):
        """Whether *message* is the focused row, which the screen reader
        reads again by itself when its reactions change."""
        messages_list = getattr(self, "messages_list", None)
        return bool(message is not None and messages_list is not None and messages_list.HasFocus()
                    and self._selection_is("messages", message.key, message.message_id))

    def _on_unread_reactions(self, data):
        """updateMessageUnreadReactions: others' reactions to your message
        that you have not seen, as a whole new list."""
        service = self._service
        chat_id, message_id = data.get("chat_id"), data.get("message_id")
        if service is None or type(chat_id) is not int or not chat_id or type(message_id) is not int:
            return
        entries = tuple(data.get("reactions") or ())
        count, previous = data.get("count"), data.get("previous_count")
        current = self._current_chat
        loaded = None
        if current is not None and current.key.chat_id == chat_id:
            loaded = next((item for item in self._messages if item.message_id == message_id), None)
        new = self._unread_reaction_tracker.update(
            chat_id, message_id, entries, loaded=loaded.unread_reactions if loaded is not None else None,
            count_rose=type(count) is int and type(previous) is int and count > previous)
        if loaded is not None and loaded.unread_reactions != entries:
            # Viewing the loaded copy is what marks them read. The reaction's
            # own interaction update fetches the message again; this one
            # need not.
            self._messages = [replace(item, unread_reactions=entries) if item is loaded else item
                              for item in self._messages]
            self._refresh_messages()
        if not new or not data.get("live"):
            return  # Read elsewhere, removed, or caught up after the start.
        try:
            announce_reactions(self, service.chat(ChatKey("telegram", self.account_id, chat_id)),
                               message_id, new, loaded, speak=not self._reaction_row_focused(loaded))
        except Exception:
            logging.debug("Telegram could not announce a reaction", exc_info=True)
