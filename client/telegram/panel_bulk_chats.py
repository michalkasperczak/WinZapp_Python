"""What can be done with several selected Telegram chats at once.

The commands, keys and menu are those of WhatsApp's chat lists
(ui/conversation_panel/chat_list_selection.py), and muting. Telegram has no
request for many chats, so each gets its own, a few at a time; the question
comes once and so does the result.
"""

from __future__ import annotations

from functools import partial

import wx

from .long_text import queued_in_order
from .panel_action_catalog import Action
from .panel_mute import can_mute
from .panel_reactions import read_chat_reactions
from .panel_selection import TelegramSelectionMixin, succeeded
from .reactions import reactions_left_unread
from .requests import chat_list


def mark_chat_read(service, chat):
    """Everything in *chat* is read, as the single chat's command does it."""
    read_chat_reactions(service, chat.key)
    steps = []
    latest = chat.last_preview
    if chat.unread_count and latest is not None and latest.message_id > 0 and not latest.send_state:
        steps.append(partial(service.view_messages, chat.key, [latest.message_id], force_read=True))
    elif chat.unread_count:
        # The newest message may be one of yours that is not sent yet.
        page = []

        def load():
            page.append(service.history(chat.key))
            return page[0]

        def view():
            sent = [item["id"] for item in page[0].result().get("messages") or ()
                    if item and item.get("id", 0) > 0 and not item.get("sending_state")]
            return service.view_messages(chat.key, sent[:1], force_read=True)

        steps += [load, view]
    if chat.is_marked_as_unread:
        steps.append(partial(service.chat_action, chat.key, "toggleChatIsMarkedAsUnread", is_marked_as_unread=False))
    return queued_in_order(steps)


class TelegramBulkChatsMixin(TelegramSelectionMixin):
    def _bulk_chat_actions(self):
        """The "Bulk actions" submenu while chats are selected, and always
        there as keys: with nothing selected they say so, as in WhatsApp."""
        selected = bool(self._selected_items("chats"))
        archive = "unarchive_selected_chats" if self._archived_selected() else "archive_selected_chats"

        def action(name, label, handler, *keys, args=()):
            return Action(name, label, handler, True, keys, chat_list_only=True, context=selected, args=args,
                          submenu="mass_actions", bulk=True)

        return (
            action("clear_selected_chats", "clear_selected_chats", "_remove_selected_chats",
                   "chats.ID_BULK_CLEAR_CHATS", args=(False,)),
            action("delete_selected_chats", "delete_selected_chats", "_remove_selected_chats",
                   "chats.ID_BULK_DELETE_CHATS", args=(True,)),
            action("archive_selected_chats", archive, "_archive_selected_chats", "chats.ID_BULK_ARCHIVE_CHATS"),
            action("read_selected_chats", "mark_selected_read", "_mark_selected_chats", "chats.ID_BULK_READ_CHATS",
                   args=(True,)),
            action("unread_selected_chats", "mark_selected_unread", "_mark_selected_chats",
                   "chats.ID_BULK_UNREAD_CHATS", args=(False,)),
            action("mute_selected_chats", "telegram_mute_selected", "_mute_selected_chats", args=(True,)),
            action("unmute_selected_chats", "telegram_unmute_selected", "_mute_selected_chats", args=(False,)),
        )

    def _selected_chat_previews(self):
        """Also those the search or a filter hides now, as in WhatsApp."""
        previews = (self._service.chat(key) for key in self._selected_items("chats")) if self._service else ()
        return [chat for chat in previews if chat is not None]

    def _archived_selected(self):
        """Whether the command takes chats out of the archive: a search finds archived ones too."""
        chats = self._selected_chat_previews()
        return all(chat.archived for chat in chats) if chats else self._open_list == "archive"

    def _selection_has_unread(self):
        return any(chat.unread_count or chat.is_marked_as_unread or reactions_left_unread(self._service, chat.key)
                   for chat in self._selected_chat_previews())

    def _bulk_chats(self):
        chats = self._selected_chat_previews()
        if not chats:
            self.main_window.output(self.i18n.t("bulk_no_chat_selection"), interrupt=True)
        return chats

    def _chats_question(self, key, chats, *notes):
        """The text of a question about *chats*: which one, if there is only
        one, and how many of them the list does not show."""
        lines = [self.i18n.t(key).format(count=len(chats)), *notes,
                 *self._unlisted_note("chats", [chat.key for chat in chats])]
        if len(chats) == 1:
            name = chats[0].title.strip() or self.i18n.t("telegram_unnamed_chat")
            lines.insert(0, self.i18n.t("telegram_bulk_one_chat").format(name=name))
        return "\n".join(lines)

    def _confirm_unlisted(self, chats, label):
        """Whether to go on. Asks, for an action with no question of its own,
        only when it would change chats that the list does not show."""
        if not self._unlisted_note("chats", [chat.key for chat in chats]):
            return True
        service = self._service
        answer = wx.MessageBox(self._chats_question("telegram_bulk_unlisted_confirm", chats),
                               self.i18n.t(label).replace("&", ""), wx.YES_NO | wx.NO_DEFAULT, self)
        return answer == wx.YES and self._service is service

    def _change_selected_chats(self, chats, step, done, left_out=0, note=""):
        """*step* gives a chat its request; *done* is what to say after."""
        keys = [chat.key for chat in chats]
        self._clear_selection("chats")
        self._say_in_progress(len(keys))
        self._chat_update_pending.update(keys)

        def report(futures):
            self._chat_update_pending.difference_update(keys)
            changed = sum(map(succeeded, futures))
            self._report_bulk(done, changed, len(keys) - changed + left_out, note)

        self._run_bulk([partial(step, chat) for chat in chats], report)

    def _archive_selected_chats(self):
        chats, service = self._bulk_chats(), self._service
        archived = self._archived_selected()
        if chats and self._confirm_unlisted(
                chats, "unarchive_selected_chats" if archived else "archive_selected_chats"):
            self._change_selected_chats(
                chats, lambda chat: service.chat_action(chat.key, "addChatToList", chat_list=chat_list(not archived)),
                "success_unarchive" if archived else "success_archive")

    def _mark_selected_chats(self, read):
        chats, service = self._bulk_chats(), self._service
        if not chats or not self._confirm_unlisted(chats, "mark_selected_read" if read else "mark_selected_unread"):
            return
        if read:
            self._change_selected_chats(chats, partial(mark_chat_read, service), "telegram_chats_marked_read")
        else:
            self._change_selected_chats(
                chats, lambda chat: service.chat_action(chat.key, "toggleChatIsMarkedAsUnread",
                                                        is_marked_as_unread=True), "telegram_chats_marked_unread")

    def _mute_selected_chats(self, mute):
        chats, service = self._bulk_chats(), self._service
        able = [chat for chat in chats if can_mute(chat)]
        if not able:
            if chats:
                self._say_none_allowed()
            return
        if not self._confirm_unlisted(able, "telegram_mute_selected" if mute else "telegram_unmute_selected"):
            return
        seconds = self._choose_mute_duration(self.chats_list) if mute else 0
        if seconds is not None and self._service is service:
            self._change_selected_chats(able, lambda chat: service.set_chat_mute(chat.key, seconds),
                                        "telegram_chats_muted" if mute else "telegram_chats_unmuted",
                                        len(chats) - len(able))

    def _remove_selected_chats(self, delete):
        """Clear or delete the selected chats, for this account only. Always
        asks, whatever the single chat's "don't show again" says. Saved
        Messages are left alone: nobody else has a copy of them."""
        if self._voice_pending():
            self.main_window.output(self.i18n.t(self._voice_busy_status()), interrupt=True)
            return
        t, service, chats = self.i18n.t, self._service, self._bulk_chats()
        saved = t("telegram_bulk_saved_left") if any(chat.is_self for chat in chats) else ""
        chats = [chat for chat in chats if not chat.is_self]
        possible = self._can_delete_chat if delete else self._can_clear_chat
        able = [chat for chat in chats if possible(chat)]
        if not able:
            if chats:
                self._say_none_allowed()
            elif saved:
                self.main_window.output(saved, interrupt=True)
            return
        notes = [t("telegram_bulk_left_out").format(count=len(chats) - len(able))] if len(able) < len(chats) else []
        prompt = self._chats_question("telegram_bulk_delete_chats_confirm" if delete
                                      else "telegram_bulk_clear_confirm", able, *notes, *filter(None, (saved,)))
        title = t("delete_chat_bulk_title" if delete else "clear_chat_bulk_title")
        if wx.MessageBox(prompt, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) != wx.YES:
            return
        if self._service is service and (able := [chat for chat in able if possible(service.chat(chat.key))]):
            self._change_selected_chats(
                able, lambda chat: service.chat_action(chat.key, "deleteChatHistory", remove_from_chat_list=delete,
                                                       revoke=False),
                "success_delete" if delete else "success_clear", len(chats) - len(able), saved)
