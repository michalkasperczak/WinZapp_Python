"""Account-local numbered chat shortcuts and their frame-level key routing."""

import logging

import wx

from core.conversation_view import ARCHIVED, MAIN
from core.quick_chats import (QUICK_CHAT_DIGITS, quick_chat_assignment_id,
                              quick_chat_assignment_label, slots_from_settings)
from telegram.panel_quick_chats import quick_chat_key, telegram_quick_chat_name
from ui.shortcut_bindings import matches, popup_item_label


def _route_telegram_quick_chat(window, shortcut_id):
    panel = getattr(window, "telegram_panel", None)
    return bool(panel is not None and panel.IsShownOnScreen() and panel.run_navigation_shortcut(shortcut_id))


def _route_combined_assignment(window, digit):
    combined = getattr(window, "combined_chats_panel", None)
    if combined is None or not combined.IsShownOnScreen():
        return False
    row = combined.selected()
    if row is None:
        window.output(window.i18n.t("quick_chat_no_focus"), interrupt=True)
    elif row.key.account_id != window.account_id:
        window.output(window.i18n.t("quick_chat_unavailable").format(digit=digit), interrupt=True)
    elif row.key.provider == "whatsapp":
        chat = combined.sources.editable_whatsapp_chat(row)
        if chat is None:
            window.output(window.i18n.t("quick_chat_unavailable").format(digit=digit), interrupt=True)
        else:
            window._assign_quick_chat(digit, chat)
    elif (chat := combined.sources.telegram_chat(row.key)) is not None:
        combined.sources.telegram._assign_telegram_quick_chat(digit, chat)
    else:
        window.output(window.i18n.t("quick_chat_unavailable").format(digit=digit), interrupt=True)
    return True


def _choose_combined_quick_chat(window, digit, labels):
    from telegram.panel_dialogs import restore_focus

    title = window.i18n.t("quick_chat_choose_provider").format(digit=digit)
    previous = wx.Window.FindFocus()
    with wx.SingleChoiceDialog(window, title, title, labels) as dialog:
        dialog.SetSelection(0)
        selected = dialog.GetSelection() if dialog.ShowModal() == wx.ID_OK else None
    restore_focus(previous)
    return selected


def _route_combined_open(window, digit):
    combined = getattr(window, "combined_chats_panel", None)
    if combined is None or not combined.IsShownOnScreen():
        return False
    if not combined.can_show():
        return True

    account = window.account_id
    jid = slots_from_settings(window.settings).get(str(digit))
    key = quick_chat_key(window.settings, account, digit)
    telegram = combined.sources.telegram
    service = getattr(telegram, "_service", None)
    choices = []
    if jid and not window.is_chat_locked(jid) and (chat := window.get_chat(jid)):
        choices.append(("WhatsApp", window.chat_display_name(chat)))
    if (key is not None and service is not None and service.account_id == account
            and service.authorization_state == "authorizationStateReady"):
        saved = service.chat(key)
        name = telegram_quick_chat_name(saved) if saved is not None else window.i18n.t("quick_chat_slot_unavailable")
        choices.append(("Telegram", name))
    if not choices:
        text = window.i18n.t("quick_chat_unavailable" if jid or key else "quick_chat_empty")
        window.output(text.format(digit=digit), interrupt=True)
        return True

    labels = [f"{digit}. {provider}, {' '.join(name.split())}" for provider, name in choices]
    selected = _choose_combined_quick_chat(window, digit, labels)
    if selected is None or window.account_id != account or not combined.IsShownOnScreen() or not combined.can_show():
        return True
    provider, _ = choices[selected]
    if provider == "WhatsApp" and slots_from_settings(window.settings).get(str(digit)) == jid:
        window._open_whatsapp_quick_chat(digit)
    elif (provider == "Telegram" and telegram._service is service
          and service.authorization_state == "authorizationStateReady"
          and quick_chat_key(window.settings, account, digit) == key):
        from main_window.content_panels import TELEGRAM_COMMAND

        if TELEGRAM_COMMAND.execute(window) is telegram:
            telegram._open_telegram_quick_chat(digit)
    else:
        window.output(window.i18n.t("quick_chat_unavailable").format(digit=digit), interrupt=True)
    return True


def whatsapp_quick_chat_choices(window, chat):
    jid = chat.get("remoteJid", "")
    if not jid or window.is_chat_locked(jid):
        return ()
    slots = slots_from_settings(window.settings)
    choices = []
    for digit in QUICK_CHAT_DIGITS:
        jid = slots.get(str(digit))
        assigned = window.get_chat(jid) if jid and not window.is_chat_locked(jid) else None
        name = window.chat_display_name(assigned) if assigned else None
        label = quick_chat_assignment_label(window.i18n, digit, occupied=bool(jid), name=name)
        title, _, chord = popup_item_label(window, label, quick_chat_assignment_id(digit)).partition("\t")
        choices.append((digit, f"{title} ({chord})" if chord else title))
    return tuple(choices)


class QuickChatsMixin:
    def _quick_chat_under_focus(self):
        """Use only the focused chat row or the visibly open conversation."""
        focus = wx.Window.FindFocus()
        panel = getattr(self, "conversations_panel", None)
        if focus is None or panel is None:
            return None
        for owner in (panel, getattr(self, "archived_conversations_panel", None),
                      getattr(self, "locked_conversations_panel", None)):
            if owner is None:
                continue
            lst = getattr(owner, "conversations_list", None)
            if focus is lst:
                index = lst.GetFocusedItem()
                chats = getattr(owner, "chats_list", ())
                return chats[index] if 0 <= index < len(chats) else None
        detail = getattr(panel, "conversation_panel", None)
        if detail is None or not detail.IsShown():
            return None
        while focus is not None:
            if focus is detail:
                return panel.conversation
            focus = focus.GetParent()
        return None

    def _assign_quick_chat(self, digit: int, chat=None):
        if chat is None:
            if _route_combined_assignment(self, digit):
                return
            if _route_telegram_quick_chat(self, f"main.quick_chat_assign[{digit}]"):
                return
            chat = self._quick_chat_under_focus()
        jid = chat.get("remoteJid", "") if isinstance(chat, dict) else ""
        if not jid:
            self.output(self.i18n.t("quick_chat_no_focus"), interrupt=True)
            return
        if self.is_chat_locked(jid):
            self.output(self.i18n.t("quick_chat_protected"), interrupt=True)
            return
        slots = self.settings.get("quick_chats")
        if not isinstance(slots, dict):
            slots = self.settings["quick_chats"] = {}
        slots[str(digit)] = jid
        self.save_settings()
        name = self.chat_display_name(chat)
        self.output(self.i18n.t("quick_chat_assigned").format(digit=digit, name=name),
                    interrupt=True)

    def _open_quick_chat(self, digit: int):
        if _route_combined_open(self, digit):
            return
        if _route_telegram_quick_chat(self, f"main.quick_chat_open[{digit}]"):
            return
        self._open_whatsapp_quick_chat(digit)

    def _open_whatsapp_quick_chat(self, digit):
        jid = slots_from_settings(self.settings).get(str(digit))
        if jid is None:
            self.output(self.i18n.t("quick_chat_empty").format(digit=digit),
                        interrupt=True)
            return
        chat = self.get_chat(jid)
        if chat is None:
            self.output(self.i18n.t("quick_chat_unavailable").format(digit=digit),
                        interrupt=True)
            return
        if self.is_chat_locked(jid):
            self.output(self.i18n.t("quick_chat_unavailable").format(digit=digit),
                        interrupt=True)
            return
        panel = getattr(self, "conversations_panel", None)
        if panel is None:
            self.output(self.i18n.t("quick_chat_unavailable").format(digit=digit),
                        interrupt=True)
            return
        origin = ARCHIVED if self.is_chat_archived(jid) else MAIN
        panel.show_chat_panel(origin, focus=False)
        if origin == ARCHIVED:
            # The archived list normally opens this pane from its own row.
            # A quick slot must also work while that list is search-filtered.
            archived = getattr(self, "archived_conversations_panel", None)
            if archived is not None:
                archived.Hide()
            panel.conversations_label.Hide()
            panel.conversations_list.Hide()
            panel.Show()
            self.content_panel.Layout()
        panel.navigate_to_conversation(chat, origin=origin)

    def _on_quick_chat_char(self, event):
        """Handle both numbered families before a focused child accelerator."""
        try:
            for digit in QUICK_CHAT_DIGITS:
                if matches(self, event, f"main.quick_chat_open[{digit}]"):
                    self._open_quick_chat(digit)
                    return
                if matches(self, event, quick_chat_assignment_id(digit)):
                    self._assign_quick_chat(digit)
                    return
        except Exception:
            logging.exception("[quick-chats] shortcut handler failed")
        event.Skip()
