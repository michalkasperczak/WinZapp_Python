"""Telegram context commands backed by WinZapp shortcut preference keys."""

from __future__ import annotations

from dataclasses import dataclass

from core.quick_chats import QUICK_CHAT_DIGITS, quick_chat_assignment_id
from core.shortcut_catalog import UNREAD_CHAT_SHORTCUTS

from .ai_messages import ai_kind
from .panel_bot_buttons import available_bot_buttons
from .panel_chat_filters import available_filters
from .long_text import length_limit
from .panel_content import message_content_choices, openable_url
from .panel_long_text import resend_kind
from .panel_media_browser import media_sender
from .panel_message_actions import EDITABLE, copy_allowed, message_delete_scopes, message_identity
from .panel_profiles import profile_title
from .panel_timeline_navigation import can_follow_sender
from .presentation import posted_by_channel
from .reactions import reactions_left_unread
from .transcriptions import (enter_transcribes, holds_transcription, inline_toggle_label, saved_value,
                             transcribable as telegram_transcribable)


SHARED_CHAT_ACTIONS = frozenset((
    "profile", "group_members", "chat_media", "add_contact", "copy_title",
    "copy_mention", "copy_phone", "copy_link", "share_link", "share_contact", "chat_pin",
    "chat_read", "chat_mute", "chat_block", "chat_archive", "chat_clear", "chat_delete", "add_member", "group_membership",
    "auto_translation", "summarize_unread_chat",
))


@dataclass(frozen=True)
class Action:
    name: str
    label: str
    handler: str
    enabled: bool = True
    keys: tuple[str, ...] = ()
    button: bool = False
    list_only: bool = False
    composer_only: bool = False
    context: bool = True
    args: tuple = ()
    submenu: str = ""
    native: bool = False
    chat_list_only: bool = False
    navigation_row: bool = False
    # Acts on everything selected; first in the menu.
    bulk: bool = False
    # What Enter on the row does, so its label names that key.
    enter: bool = False
    # What the menu item does where it differs from the key's (WhatsApp's
    # "Translate the selected messages" starts a run; its key also cancels one).
    menu_handler: str = ""


def quick_chat_assignment_actions(chat, *, enabled, menu=False):
    return tuple(Action(
        f"quick_chat_assign_{digit}", "quick_chat_assign_menu" if menu else "quick_chat_assign_shortcut",
        "_assign_telegram_quick_chat", enabled, (quick_chat_assignment_id(digit),),
        context=menu, args=(digit, chat) if menu else (digit,),
        submenu="quick_chats_menu" if menu else "",
    ) for digit in QUICK_CHAT_DIGITS)


def profile_copy_actions(profile, *, view="chats"):
    if profile is None:
        return ()
    keys = ("chats.ID_ALT_SHIFT_C_LIST",)
    fields = (("title", "telegram_copy_name"), ("mention", "telegram_copy_username"),
              ("phone", "copy_number"), ("link", "telegram_copy_profile_link"))
    return tuple(Action(f"copy_{field}", label, "_copy_profile_field",
                        keys=keys if field == "phone" and view == "chats" else (),
                        args=(view, field), submenu="telegram_copy")
                 for field, label in fields if getattr(profile, field))


class TelegramActionCatalogMixin:
    def _filter_actions(self, ready):
        return tuple(Action(f"filter_{key}", label, "_set_chat_filter", ready, keys, args=(key,),
                            context=False, chat_list_only=True) for key, label, keys in available_filters(self._open_list))

    def _people_action(self, chat, view, ready):
        # A channel's are behind a button of its info window.
        return Action("group_members", "telegram_group_members",
                      "_on_group_members", bool(ready and chat and chat.is_group
                                                and self._service.can_view_group_members(chat.key)), args=(view,))

    def _group_membership_action(self, chat, view):
        enabled = bool(chat and chat.has_membership
                       and (chat.can_leave or (not chat.member_chat and chat.can_join))
                       and chat.key not in self._chat_update_pending and not self._voice_pending())
        if chat and chat.is_channel:
            label = "channels_unfollow" if chat.member_chat else "channels_follow"
        else:
            label = "leave_group" if chat and chat.member_chat else "group_join_action"
        return Action("group_membership", label,
                      "_on_group_membership", enabled, ("telegram_list.group_membership",),
                      list_only=view == "current", chat_list_only=view == "chats", args=(view,))

    def _timeline_actions(self, selected):
        sender = can_follow_sender(self._current_chat, selected)
        actions = (
            ("previous_media", "media", -1, bool(selected)), ("next_media", "media", 1, bool(selected)),
            ("previous_sender", "sender", -1, sender), ("next_sender", "sender", 1, sender),
            ("previous_forward", "forward", -1, bool(selected)), ("next_forward", "forward", 1, bool(selected)),
        )
        return (
            Action("quote", "goto_quoted", "_go_to_quoted_message", bool(selected and selected.reply_to_message_id),
                   ("telegram_list.quote", "messages.ID_ALT_SHIFT_Q"), list_only=True),
            Action("reply_return", "telegram_return_to_reply", "_return_to_reply", self._can_return_to_reply(selected),
                   ("telegram_list.reply",), list_only=True),
            *(Action(name, f"telegram_{name}", "_jump_filtered", enabled, (f"telegram_list.{name}",),
                     list_only=True, args=(kind, direction), submenu="telegram_timeline_navigation")
              for name, kind, direction, enabled in actions),
        )

    def _forum_actions(self, chat):
        return (
            Action("forum_topics", "telegram_forum_topics", "_on_choose_topic",
                   bool(self._service and chat and chat.is_forum and not self._voice_pending()),
                   ("telegram_list.forum_topics",)),
            Action("previous_topic", "telegram_previous_topic", "_step_topic", self._can_step_topic(-1),
                   ("telegram_list.previous_topic",), args=(-1,)),
            Action("next_topic", "telegram_next_topic", "_step_topic", self._can_step_topic(1),
                   ("telegram_list.next_topic",), args=(1,)),
        )

    def _chat_list_actions(self, ready):
        # About the whole list, so by its controls rather than in a chat's menu.
        # In an open chat too, as in WhatsApp.
        return (
            Action("new_chat", "new_conversation", "_on_new_telegram_chat", ready and not self._voice_pending(),
                   ("chats.ID_CTRL_N",), context=False),
            Action("search_chats", "search_conversations", "_focus_chat_search", ready, ("chats.ID_CTRL_F",),
                   context=False),
        )

    def _chat_actions(self, view="chats"):
        if view == "shared_chats":
            self._forget_offers()  # Not among what _offers() follows: read when asked.
        chat = self._selected_chat() if view == "chats" else self._chat_in_view(view)
        profile = self._profile_for(view)
        ready = bool(self._service and self._service.authorization_state == "authorizationStateReady")
        idle = bool(chat and chat.key not in self._chat_update_pending)
        actions = (
            Action("open", "telegram_open_chat", "_open_selected_chat", bool(chat)),
            Action("paste_chat_text", "paste_text_in_chat", "_paste_selected_chat_text",
                   view == "chats" and ready and self._can_paste_chat_text(chat),
                   ("chats.paste_text",), chat_list_only=True),
            *self._chat_list_actions(ready),
            *(Action(key, label, "_jump_unread_chat", ready, (key,), chat_list_only=True,
                     args=(direction,)) for key, label, direction in UNREAD_CHAT_SHORTCUTS),
            Action("search_public", "telegram_search_public", "_on_search_public", ready, context=False),
            Action("chat_filters", "conv_filter_label", "_choose_chat_filter", ready, ("chats.ID_FILTER_FOCUS",),
                   context=False),
            *self._filter_actions(ready),
            *quick_chat_assignment_actions(chat, enabled=bool(chat and ready), menu=True),
            Action("profile", profile_title(chat), "_on_profile",
                   bool(profile), ("chats.ID_CONV_DATA_LIST",), args=(view,)),
            self._people_action(chat, view, ready),
            Action("chat_media", "telegram_chat_media", "_browse_chat_media", bool(chat), args=(view,)),
            Action("add_contact", "add_contact", "_on_add_contact", self._can_add_contact(profile), args=(view,)),
            *profile_copy_actions(profile, view=view),
            Action("share_link", "telegram_share_profile", "_share_profile", bool(profile and profile.link),
                   args=("link", view), submenu="telegram_share_menu"),
            Action("share_contact", "telegram_share_phone", "_share_profile", bool(profile and profile.phone),
                   args=("phone", view), submenu="telegram_share_menu"),
            Action("chat_pin", "unpin_chat" if chat and chat.is_pinned else "pin_chat", "_toggle_chat_pin",
                   idle, ("chats.ID_PIN_LIST",), args=(view,)),
            Action("chat_read", "mark_as_read" if chat and (chat.unread_count or chat.is_marked_as_unread
                                                            or reactions_left_unread(self._service, chat.key))
                   else "mark_as_unread", "_toggle_chat_read", idle, ("chats.ID_TOGGLE_READ_LIST",), args=(view,)),
            # WhatsApp's chat item (panel_ai_summary.py): the chat is not opened.
            self._summary_chat_action(chat, view),
            self._mute_action(chat, view),
            self._block_action(chat, view),
            Action("chat_archive", "unarchive_chat" if chat and chat.archived else "archive_chat", "_move_chat_archive",
                   idle, ("chats.ID_ARCHIVE_LIST",), args=(view,)),
            Action("chat_clear", "clear_chat", "_clear_chat", self._can_clear_chat(chat), ("chats.ID_CLEAR_LIST",),
                   chat_list_only=True, args=(view,)),
            Action("chat_delete", "delete_chat", "_delete_chat",
                   self._can_delete_chat(chat), ("chats.ID_DELETE_CONV",),
                   chat_list_only=True, args=(view,)),
            Action("add_member", "group_data_add_member_btn", "_on_add_group_member", bool(chat and chat.can_invite),
                   args=(view,)),
            self._group_membership_action(chat, view),
            self._auto_translation_action(chat, view),
        )
        if view == "shared_chats":
            return tuple(action for action in actions
                         if action.name in SHARED_CHAT_ACTIONS or action.submenu == "quick_chats_menu")
        return actions

    def _selected_message_actions(self, selected, properties):
        profile = self._profile_for("messages")
        can_copy = copy_allowed(self._current_chat, selected, properties)
        file_copy = bool(can_copy and selected.file_id)
        links = bool(can_copy and selected.links)
        contact_number = bool(can_copy and selected.contact_phone)
        delete_scopes = message_delete_scopes(self._current_chat, properties, selected)
        open_links, open_file = message_content_choices(self._current_chat, selected, properties)
        open_label = ("open_link" if len(open_links) == 1 and not open_file else
                      "telegram_open_attachment" if open_file and not open_links else "telegram_open_content")
        chat = self._current_chat
        group = bool(chat and chat.is_group and self._service)
        channel = bool(chat and chat.is_channel)
        # Such a post has no sender apart from the channel.
        channel_post = posted_by_channel(chat, selected)
        bot = bool(chat and chat.is_bot and self._service)
        sponsor = self._sponsor if chat and chat.shows_ads and self._service else None
        transcribable = telegram_transcribable(selected)
        saved_transcription = transcribable and saved_value(self.main_window, selected) is not None
        # Alt+Shift+Delete deletes what is kept of any model, a picture's
        # description too, and says when there is none, as in WhatsApp; the
        # menu offers it only when there is one.
        kept_transcription = holds_transcription(self.main_window, selected)
        # WhatsApp's AI item and its name for the kind (ui/conversation_panel/ai_actions.py).
        offers = self._offers()
        ai_label = self._ai_action_label(selected, offers)
        contact_view = "messages"
        contact_profile = profile if selected and not selected.is_outgoing else None
        if chat and chat.kind == "chatTypePrivate":
            contact_view = "current"
            contact_profile = self._profile_for(contact_view)
        return (
            # Where Enter transcribes, Alt+Shift+N's item is the one that plays
            # the video (WhatsApp's menu has it once).
            Action("view_media", "telegram_open_photo" if selected and selected.kind == "messagePhoto" else "open_video_menu",
                   "_view_media", self._can_view_media(selected), context=not enter_transcribes(self, selected)),
            Action("open_location", "open_location", "_open_location", bool(selected and selected.location)),
            Action("open_contact", "converse", "_open_contact",
                   bool(self._service and selected and (selected.contact_user_id or selected.contact_phone))),
            Action("open_poll", "telegram_poll_open", "_open_poll", bool(self._service and selected and selected.poll)),
            Action("bot_buttons", "telegram_message_bot_actions", "_on_bot_buttons",
                   bool(available_bot_buttons(selected, can_copy, chat=chat)), button=True, list_only=True),
            Action("open_content", open_label, "_open_message_content", bool(open_links or open_file), list_only=True,
                   enter=self._enter_action(selected) == "open_content"),
            Action("open_attachment", "telegram_open_attachment", "_open_selected_attachment",
                   open_file, button=True, context=False),
            # WhatsApp's Describe/Transcribe and Summarize buttons beside the messages.
            Action("ai_button", ai_label or "ai_describe_image_menu", "_on_telegram_ai_action",
                   self._ai_button_shown(ai_label, offers), button=True, context=False),
            self._summary_button_action(),
            Action("show_folder", "show_in_folder", "_show_saved_attachment", file_copy,
                   ("message_list.show_folder",), list_only=True,
                   context=message_identity(selected) in self._saved_attachments),
            Action("bot_start", "telegram_bot_start", "_start_private_bot", bool(
                bot and not chat.last_activity and not self._voice_pending())),
            Action("bot_commands", "telegram_bot_commands", "_insert_bot_command", bool(
                bot and chat.can_send and not self._voice_pending())),
            Action("sponsor_open", "telegram_ad_open", "_open_sponsor", bool(sponsor and openable_url(sponsor.url))),
            Action("sponsor_details", "telegram_ad_details", "_sponsor_details", bool(sponsor)),
            Action("sponsor_report", "telegram_ad_report", "_report_sponsor", bool(sponsor and sponsor.can_report)),
            Action("show_text", "show_msg_text", "_show_telegram_text", bool(selected and selected.text),
                   ("messages.ID_ALT_C",)),
            Action("message_data", "message_data", "_show_telegram_message_data", bool(selected and self._service),
                   ("messages.ID_ALT_SHIFT_D",), list_only=True),
            # WhatsApp's translation items (panel_translation.py).
            *self._translation_actions(selected),
            self._auto_translation_action(chat, "current"),
            # WhatsApp's AI summaries (panel_ai_summary.py).
            *self._ai_summary_actions(selected),
            # Where WhatsApp has it, named for the message's kind also while
            # Online AI is off (the key list).
            Action("ai_action", self._ai_action_name(selected, ai_label), "_on_telegram_ai_action",
                   ai_kind(selected) is not None, ("messages.ID_AI_ACTION",), list_only=True, context=bool(ai_label)),
            # WhatsApp's items: Alt+Shift+N does what Enter and Space do not.
            Action("transcribe_inline", inline_toggle_label(self, selected), "_telegram_inline_toggle",
                   transcribable, ("messages.ID_ALT_SHIFT_N",), list_only=True),
            Action("transcribe", "transcription_view" if saved_transcription else "transcribe_message",
                   "_transcribe_telegram_message", transcribable, ("messages.ID_ALT_SHIFT_T",), list_only=True),
            Action("transcribe_again", "transcription_transcribe_again", "_transcribe_telegram_again",
                   saved_transcription, list_only=True),
            Action("transcription_delete", "transcription_delete", "_delete_telegram_transcription",
                   selected is not None, ("messages.ID_ALT_SHIFT_DELETE",), list_only=True,
                   context=kept_transcription),
            Action("reply_private", "reply_private", "_on_reply_privately", self._can_reply_privately(selected),
                   ("messages.ID_ALT_SHIFT_R",)),
            Action("save_telegram", "telegram_save_to_saved", "_save_in_telegram",
                   bool(chat and not chat.is_self and can_copy and properties.get("can_be_forwarded")
                        and not self._saving_to_telegram), ("messages.ID_CTRL_SHIFT_O",), list_only=True),
            Action("copy", "copy_caption" if selected and selected.file_id else "copy_message_text",
                   "_copy_message", bool(can_copy and selected.text),
                   () if contact_number else ("messages.ID_CTRL_C",) if not file_copy
                   else ("messages.ID_CTRL_SHIFT_C",) if not links else (), list_only=True),
            Action("copy_contact_number", "contact_copy_number", "_copy_contact_number", contact_number,
                   ("messages.ID_CTRL_C",), list_only=True),
            Action("copy_file", "copy_file", "_copy_attachment", file_copy,
                   ("messages.ID_CTRL_C",), list_only=True),
            Action("copy_content_link", "copy_link" if not links or len(selected.links) == 1 else "links_list_label",
                   "_copy_content_link", links, ("messages.ID_CTRL_SHIFT_C",), list_only=True),
            Action("copy_link", "telegram_copy_message_link", "_copy_message_link", bool(properties.get("can_get_link"))),
            Action("sender_profile", "telegram_sender_profile", "_on_profile", bool(profile and not channel_post),
                   args=("messages",)),
            Action("add_contact", "add_contact", "_on_add_contact",
                   self._can_add_contact(contact_profile), args=(contact_view,)),
            # Ctrl+Shift+D, as in a WhatsApp chat, unless it discards a recording.
            Action("group_info", profile_title(chat), "_on_profile",
                   bool(group or channel and self._service or self._profile_for("current")),
                   () if self._voice_pending() else ("messages.ID_CTRL_SHIFT_D",), args=("current",)),
            self._people_action(chat, "current", bool(self._service)),
            *self._forum_actions(chat),
            Action("chat_media", "telegram_chat_media", "_browse_chat_media", bool(chat), args=("current",)),
            Action("sender_media", "telegram_sender_media", "_browse_sender_media",
                   bool(media_sender(selected) and not channel_post)),
            Action("search_in_chat", "search_in_conv", "_open_find", bool(chat), ("messages.ID_CTRL_SHIFT_F",)),
            *self._chat_list_actions(bool(self._service)),
            self._group_membership_action(chat, "current"),
            self._mute_action(chat, "current"),
            self._block_action(chat, "current"),
            Action("chat_clear", "clear_chat", "_clear_chat", self._can_clear_chat(chat), ("messages.ID_CTRL_SHIFT_L",),
                   args=("current",)),
            Action("forward", "forward_message", "_forward_selected", bool(can_copy and properties.get("can_be_forwarded")),
                   ("messages.ID_CTRL_SHIFT_E",), args=(False,)),
            Action("share_copy", "telegram_share_copy", "_forward_selected", bool(can_copy and properties.get("can_be_copied")),
                   args=(True,)),
            Action("message_pin", "unpin_message" if selected and selected.is_pinned else "pin_message",
                   "_toggle_message_pin", bool(properties.get("can_be_pinned") and not self._voice_pending()),
                   ("telegram_list.pin_message", "messages.ID_CTRL_SHIFT_P"), list_only=True),
            Action("edit_message", "edit_message", "_edit_selected_message",
                   bool(selected and selected.kind in EDITABLE and properties.get("can_be_edited")),
                   ("messages.ID_ALT_E",)),
            Action("resend_message", "resend_message", "_resend_selected_message",
                   bool(self._service and resend_kind(selected, length_limit(self._service))
                        and not self._resend_pending(selected)),
                   ("messages.ID_CTRL_SHIFT_Y",), list_only=True),
            self._select_row_action("messages"),
            Action("delete_message", "delete_message", "_delete_selected_message", delete_scopes,
                   ("messages.ID_DELETE_MSG",), list_only=True),
            *self._timeline_actions(selected),
        )
