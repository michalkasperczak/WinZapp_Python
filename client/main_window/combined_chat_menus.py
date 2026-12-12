"""Ask the owner of the selected conversation to supply its menu."""

import wx

from core.keyboard_shortcuts import SECTION, binding_for
from core.shortcut_catalog import SHORTCUTS, UNREAD_CHAT_SHORTCUTS
from telegram.panel_action_catalog import Action
from telegram.panel_block import BLOCK_LIST_SHORTCUT, block_refusal
from telegram.panel_unavailable_keys import refuse_chat_command
from ui.shortcut_bindings import event_chord, matches, popup_item_label
from ui.unread_navigation import append_unread_actions


_CHAT_SHORTCUTS = tuple(shortcut for shortcut in SHORTCUTS if shortcut.scope in ("chats", "telegram_list"))
PIN_CHAT_SHORTCUT = "chats.ID_PIN_LIST"
DELETE_CHAT_SHORTCUT = "chats.ID_DELETE_CONV"
MUTE_LIST_SHORTCUT = "chats.ID_MUTE_LIST"


def chat_command_label(window, label_key, shortcut_id):
    label, _, shortcut = popup_item_label(window, window.i18n.t(label_key), shortcut_id).partition("\t")
    return f"{label} ({shortcut})" if shortcut else label


def without_accelerator_labels(menu):
    for item in menu.GetMenuItems():
        submenu = item.GetSubMenu()
        if submenu is not None:
            without_accelerator_labels(submenu)
        if not item.IsSeparator():
            item.SetItemLabel(item.GetItemLabelText().replace("&", "&&"))


def telegram_menu_actions(panel, chat):
    menu = [Action("open", "telegram_open_chat", "")]
    if chat.is_forum:
        menu.append(Action("forum_topics", "telegram_forum_topics", "", keys=("telegram_list.forum_topics",)))
        menu.append(Action("latest", "telegram_latest_topic_message", "", keys=("main.ID_ALT_2",)))
        if chat.can_send:
            menu.append(Action("compose", "telegram_resume_topic", "", keys=("messages.ID_ALT_FOCUS_FIELD",)))
    menu.extend(action for action in panel._chat_actions("shared_chats") if action.enabled and action.context)
    return menu


def show_combined_chat_menu(combined, row):
    sources = combined.sources
    key = row.key
    if key.provider == "whatsapp" and (chat := sources.editable_whatsapp_chat(row)) is not None:
        paste = (lambda: combined.paste_selected(row)) if sources.can_paste_text(row) else None
        sources.whatsapp._show_chat_context_menu(chat, popup=combined.list, on_open=lambda: combined.open(row),
                                                 on_paste=paste, unread_jump=combined._jump_unread_chat)
        return
    if key.provider == "telegram" and (chat := sources.telegram_chat(key)) is not None:
        telegram = sources.telegram
        actions = telegram_menu_actions(telegram, chat)
        actions.extend(Action(command, label, "", keys=(command,), args=(direction,))
                       for command, label, direction in UNREAD_CHAT_SHORTCUTS)
        if sources.can_paste_text(row):
            actions.insert(1, Action("paste_chat_text", "paste_text_in_chat", "", keys=("chats.paste_text",)))
        selection = telegram._popup_actions(combined.list, actions)
        if selection and telegram._selection_is("shared_chats", key):
            if selection[0] in ("open", "forum_topics"):
                combined.open(row)
            elif selection[0] == "paste_chat_text":
                combined.paste_selected(row)
            elif selection[0] == "latest":
                combined.open(row, navigation="main.ID_ALT_2")
            elif selection[0] == "compose":
                combined.open(row, navigation="messages.ID_ALT_FOCUS_FIELD")
            elif (direction := next((step for command, _, step in UNREAD_CHAT_SHORTCUTS
                                    if command == selection[0]), 0)):
                combined._jump_unread_chat(direction)
            else:
                telegram._run_action("shared_chats", selection[0])
        return
    menu = wx.Menu()
    try:
        item = menu.Append(wx.ID_ANY, combined.i18n.t("telegram_open_chat"))
        menu.Bind(wx.EVT_MENU, lambda event: wx.CallAfter(combined.open, row), item)
        append_unread_actions(menu, combined.window, UNREAD_CHAT_SHORTCUTS, combined._jump_unread_chat)
        if key.account_id != combined.window.account_id:
            options = menu.Append(wx.ID_ANY, combined.i18n.t("combined_chats_remote_menu"))

            def open_account_options(event):
                if combined.can_show() and not sources.open_from_other_account(row, menu=True):
                    combined.window.output(combined.i18n.t("combined_chats_unavailable"))

            menu.Bind(wx.EVT_MENU, open_account_options, options)
        combined.list.PopupMenu(menu)
    finally:
        menu.Destroy()


def refuse_combined_list_shortcut(combined, event):
    """A chat command the list lacks, or the selected chat does not allow,
    says so rather than reach the window's menu bar."""
    chord = event_chord(event)
    focus = "list" if combined.list.HasFocus() else "text" if combined.search.HasFocus() else ""
    return refuse_chat_command(combined.window, chord, focus, "shared_chats")


def run_combined_list_shortcut(combined, event):
    if not combined.list.HasFocus() or (row := combined.selected()) is None:
        return False
    if matches(combined.window, event, "chat_selection.select"):
        # Selecting several chats, which belong to different sessions here.
        combined.window.output(combined.i18n.t("telegram_selection_not_shared"), interrupt=True)
        return True
    if matches(combined.window, event, "chats.paste_text"):
        if not combined.sources.can_paste_text(row) and not combined.sources.opening_blocked():
            return False
        combined.paste_selected(row)
        return True
    mute = matches(combined.window, event, MUTE_LIST_SHORTCUT)
    if row.key.provider == "whatsapp":
        sources = combined.sources
        if matches(combined.window, event, DELETE_CHAT_SHORTCUT):
            if (chat := sources.editable_whatsapp_chat(row)) is None:
                return False
            sources.whatsapp._on_menu_delete_chat(chat["remoteJid"], parent=combined)
            return True
        if not mute and not matches(combined.window, event, PIN_CHAT_SHORTCUT):
            return False
        if (chat := sources.editable_whatsapp_chat(row)) is None:
            combined.window.output(combined.i18n.t("combined_chats_unavailable"))
        elif mute:
            sources.whatsapp._popup_mute_menu(chat["remoteJid"], combined.list)
        else:
            jid = chat["remoteJid"]
            _, execute = sources.whatsapp._chat_pin_action(jid)
            execute(jid)
        return True
    chord = event_chord(event)
    settings = combined.window.settings.get(SECTION, {})
    composing = matches(combined.window, event, "messages.ID_ALT_FOCUS_FIELD")
    if not composing and not any(binding_for(shortcut, settings, combined.i18n.t) == chord for shortcut in _CHAT_SHORTCUTS):
        return False
    telegram = combined.sources.telegram
    chat = combined.sources.telegram_chat(row.key)
    if telegram is None or chat is None:
        if mute:
            combined.window.output(combined.i18n.t("combined_chats_unavailable"))
        return mute
    if chat.is_forum and matches(combined.window, event, "telegram_list.forum_topics"):
        combined.open(row)
        return True
    if composing and chat.is_forum and chat.can_send:
        combined.open(row, navigation="messages.ID_ALT_FOCUS_FIELD")
        return True
    action = telegram._find_action_for_key("shared_chats", chord, in_chat_list=True)
    if action is None:
        if not matches(combined.window, event, BLOCK_LIST_SHORTCUT):
            return False
        combined.window.output(combined.i18n.t(block_refusal(chat)), interrupt=True)
        return True
    telegram._run_action("shared_chats", action)
    return True
