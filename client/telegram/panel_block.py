"""Block and unblock people as WhatsApp's Ctrl+Shift+B does, and the window
that shows who somebody is, with what can be done about them."""

from __future__ import annotations

import wx

from .block_list import sender_chat_id
from .modal_windows import any_open, is_on_top, is_open, native_window, show_modal
from .panel_action_catalog import Action
from .panel_dialogs import InfoDialog, restore_focus
from .panel_profiles import profile_lines
from .profiles import Profile


BLOCK_LIST_SHORTCUT = "chats.ID_BLOCK_LIST"
#: A question or window that closes makes the screen reader drop what is said meanwhile.
_SAY_AFTER_WINDOW_MS = 300


def user_sender(user_id):
    return {"@type": "messageSenderUser", "user_id": user_id}


def block_refusal(chat) -> str:
    """Why Ctrl+Shift+B does nothing in a chat that cannot be blocked."""
    if chat is None:
        return "telegram_command_unavailable_here"
    return "telegram_block_refused" if chat.kind == "chatTypePrivate" else "telegram_block_people_only"


class TelegramBlockMixin:
    def _block_action(self, chat, view):
        """In WhatsApp's place: in the chat's menu, but not in its messages'."""
        return Action("chat_block", "unblock_contact" if chat and chat.is_blocked else "block_contact",
                      "_toggle_telegram_block", bool(self._service and chat and chat.can_block),
                      ("messages.ID_CTRL_SHIFT_B",) if view == "current" else (BLOCK_LIST_SHORTCUT,),
                      context=view != "current", args=(view,))

    def _toggle_telegram_block(self, view="chats"):
        chat = self._chat_in_view(view)
        if self._service is None or chat is None or not chat.can_block:
            return
        user_id = chat.key.chat_id  # a private chat's is its person's
        parent = self.main_window.combined_chats_panel if view == "shared_chats" else self
        self._change_block(user_sender(user_id), chat.title or self.i18n.t("telegram_unnamed_chat"),
                           not self._service.is_blocked(user_id), parent)

    def _change_block(self, sender, name, block, parent, done=None):
        """Ask over *parent*, then block or unblock *sender*, called *name*.
        *done* is called once Telegram has agreed."""
        t, service, chat_id = self.i18n.t, self._service, sender_chat_id(sender)
        question = t("block_confirm_msg" if block else "unblock_confirm_msg").format(name=name)
        caption = f"{t('block_contact' if block else 'unblock_contact')} (Telegram)"
        with native_window():
            answer = wx.MessageBox(question, caption, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, parent)
        if answer != wx.YES or service is None or self._service is not service:
            return

        def say(key, **fields):
            def now():
                if self and not self.IsBeingDeleted():
                    self._set_status(key, everywhere=True, **fields)

            wx.CallLater(_SAY_AFTER_WINDOW_MS, now)

        def changed(_):
            if done is not None:
                done()
            if block:
                self._leave_blocked_chat(chat_id)
                say("telegram_block_done", name=name)
            elif sender.get("user_id") and service.chat_is_listed(chat_id):
                say("telegram_unblock_done_chat", name=name)
            else:  # A channel's chat was never hidden.
                say("telegram_unblock_done", name=name)

        failed = "block_contact_failed" if block else "unblock_contact_failed"
        self._after_operation(service.set_blocked(sender, block), changed, fallback=lambda: say(failed))

    def _leave_blocked_chat(self, chat_id) -> bool:
        """Close the open chat if it is that of somebody just blocked here;
        whether that took the user to another place. Where the chat cannot be
        left now, it goes when the user leaves it."""
        chat = self._current_chat
        if (chat is None or chat.key.chat_id != chat_id or self._voice_pending() or any_open()
                or not self.IsEnabled()):
            return False
        inside = (self.IsShownOnScreen() and self.messages_pane.IsShown()
                  and self._command_view(wx.Window.FindFocus()) == "messages")
        if inside:
            self._refresh_chats()  # so that the cursor is on another chat as the list gets the focus
            self._on_back()
            return True
        self._close_current_chat()
        if self.messages_pane.IsShown():
            self._show_pane("chats", focus=False)
        return False

    # The window about a person

    def _show_person(self, user_id, valid, **window):
        """The window about a person, once Telegram has given their details
        and only while *valid*."""
        future = self._service.request({"@type": "getUserFullInfo", "user_id": user_id})
        self._after_operation(future, lambda info: self._open_person_info(user_id, info, **window), valid=valid,
                              fallback=lambda: self._open_person_info(user_id, {}, **window))

    def _open_person_info(self, user_id, info, *, parent=None, note="", message=None, changed=None):
        """*note*: one more line. *message*: what to report from a group.
        *changed* is called when somebody may have been blocked or unblocked."""
        t, service = self.i18n.t, self._service
        previous = wx.Window.FindFocus()
        # A window about the person of a chat, rather than of a group, has no
        # more to say once they are blocked: their chat is gone.
        of_chat = parent is None and (message is None or message.key.chat_id == user_id)
        blocked_here = False

        def profile():
            return service.user_identity(user_id) or Profile(user_id=user_id)

        def name():
            return profile().display_name or t("unknown_contact")

        def lines():
            found = profile_lines(self.i18n, profile(), info)
            if service.is_blocked(user_id):
                found.insert(1, t("telegram_blocked_line"))
            return list(filter(None, (*found, note))) or [t("telegram_profile_empty")]

        def update():
            dialog.show_lines(lines())
            block_button.SetLabel(t("unblock_contact" if service.is_blocked(user_id) else "block_contact"))
            dialog.offer(block=service.can_block(user_id), report=bool(self._how_to_report(user_id, message)),
                         add_contact=self._can_add_contact(profile()))

        def refresh():
            if is_open(dialog):
                update()
            elif changed is not None:
                changed()

        def block_changed():
            nonlocal blocked_here
            blocked_here = service.is_blocked(user_id)
            if of_chat and blocked_here and is_on_top(dialog):
                dialog.EndModal(wx.ID_CLOSE)
            else:
                refresh()

        def block(event):
            if not service.can_block(user_id):
                self._set_status("telegram_block_refused", everywhere=True)
            else:
                self._change_block(user_sender(user_id), name(), not service.is_blocked(user_id), dialog,
                                   block_changed)
                restore_focus(block_button)

        def report(event):
            self._report_person(user_id, name(), message, dialog, refresh)

        def add_contact(event):
            self._add_contact(profile, parent=dialog, done=refresh)

        # Report first: of a blocked stranger Telegram takes none any more.
        commands = (("report", t("telegram_report"), report), ("block", t("block_contact"), block),
                    ("add_contact", t("add_contact").replace("&", ""), add_contact))
        with InfoDialog(parent or self, t("telegram_profile"), lines(), commands) as dialog:
            block_button = dialog.buttons["block"]
            update()
            show_modal(dialog)
        if changed is not None:
            changed()
        if parent is None:
            if not (blocked_here and self._service is service and self._leave_blocked_chat(user_id)):
                self._after_window(service, previous, None)
        else:
            restore_focus(previous)
