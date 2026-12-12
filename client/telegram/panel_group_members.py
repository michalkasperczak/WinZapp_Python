"""A Telegram group's or channel's people, and what can be done with each."""

from __future__ import annotations

import wx

from .modal_windows import native_window, show_modal
from .panel_dialogs import restore_focus, show_profile_text
from .panel_profiles import profile_lines
from .people import (DELETED, USER, PeopleList, can_remove, main_command, no_rights, person_commands,
                     person_from_td, person_label, removal_failure, removal_request, role_label, summary)
from .people_dialog import TelegramPeopleDialog


_PAGE_SIZE = 200  # the most Telegram gives at once


class PeopleBrowser:
    """What the people window shows and does, for one group or channel.

    *view* (a TelegramPeopleDialog) only shows rows; it is None before the
    window opens and after it closes. The rows on screen are always those of
    *shown*: everyone, or the people one search found.
    """

    def __init__(self, panel, service, chat, kind, group_id, opened_from):
        self.panel, self.service, self.chat = panel, service, chat
        self.i18n = panel.i18n
        self.kind, self.group_id = kind, group_id
        self.opened_from = opened_from
        self.everyone = self.shown = PeopleList()
        self.view = None
        self.write_to = None       # the chat to open once the window is closed
        self._readable = None      # None until Telegram says whether the people may be read
        self._removing = set()
        self._opening = False
        self._asking = False       # a menu or another window is open over this one

    # ── the window ────────────────────────────────────────────────────────

    def chat_name(self):
        identity = self.service.chat_identity(self.chat.key)
        return (identity.title if identity else "") or self.chat.title

    def title(self):
        if self.chat.is_channel:
            return self.i18n.t("channel_people_title").format(name=self.chat_name())
        return f"{self.i18n.t('telegram_group_members').replace('&', '')}: {self.chat_name()}"

    def browse(self, parent):
        with TelegramPeopleDialog(parent, self, self.title()) as view:
            self.view = view
            self.start()
            try:
                show_modal(view)
            finally:
                view.stop_search()
                self.view = None

    def alive(self):
        return self.view is not None and self.panel._service is self.service

    def _say(self, text):
        self.panel.main_window.output(text)

    def _tell(self, text):
        self.view.show_status(text)
        self._say(text)

    def _unavailable(self):
        return (self.i18n.t("channel_people_unavailable") if self.chat.is_channel
                else self.i18n.t("telegram_group_members_unavailable"))

    def _nobody(self):
        """The row that stands in an empty list."""
        people = self.shown
        if people.failed or self._readable is False:
            return self._unavailable()
        if people.loading or self._readable is None:
            return self.i18n.t("loading")
        return self.i18n.t("no_results") if people.query else self._unavailable()

    # ── reading ───────────────────────────────────────────────────────────

    def start(self):
        operation = "getBasicGroupFullInfo" if self.kind == "basic_group" else "getSupergroupFullInfo"
        request = self.service.request({"@type": operation, f"{self.kind}_id": self.group_id})
        self.panel._after_operation(request, self._group_known, valid=self.alive,
                                    fallback=lambda: self._group_known({}))

    def _group_known(self, info):
        if self.kind == "basic_group":
            members = info.get("members") or ()
            self._readable = bool(members)
            people = self._people(members)
            self.everyone.add(people, received=len(members), total=len(people))
            if self.shown.query:
                self.shown = self._found(self.shown.query)
            self._fill()
            return
        self._readable = info.get("can_get_members") is True
        self.service.remember_group_member_access(self.group_id, info.get("can_get_members"))
        if self._readable:
            self._read_page(self.shown)
        else:
            self._fill()

    def _people(self, members):
        service = self.service
        found = (person_from_td(raw, service.member_identity, service.user_type, self.i18n) for raw in members)
        return [person for person in found if person is not None]

    def _read_page(self, people):
        if people.loading or not people.more or not self._readable:
            return
        people.loading, people.failed = True, False
        kind = {"@type": "supergroupMembersFilterRecent"}
        if people.query:
            kind = {"@type": "supergroupMembersFilterSearch", "query": people.query}

        def received(result):
            people.loading = False
            members = result.get("members") or ()
            new = people.add(self._people(members), received=len(members), total=result.get("total_count") or 0)
            if people is self.shown:
                self._fill(new)

        def failed():
            people.loading, people.failed = False, True
            if people is not self.shown:
                return
            if people.people:
                self._tell(self._unavailable())
            else:
                self._fill()

        request = self.service.request({"@type": "getSupergroupMembers", "supergroup_id": self.group_id,
                                        "filter": kind, "offset": people.offset, "limit": _PAGE_SIZE})
        self.panel._after_operation(request, received, valid=self.alive, fallback=failed)

    def load_more(self):
        self._read_page(self.shown)

    def search(self, query):
        query = " ".join(query.split())
        if query == self.shown.query:
            return
        if not query:
            self.shown = self.everyone
        elif self.everyone.complete:
            self.shown = self._found(query)
        else:
            self.shown = PeopleList(query)
        if self.shown.pages or self._readable is False:
            self._fill()
            return
        self._read_page(self.shown)
        self._show_rows()
        self.view.show_status(self._nobody())

    def _found(self, query):
        return self.everyone.matching(query, self._label)

    # ── rows ──────────────────────────────────────────────────────────────

    def _label(self, person):
        return person_label(person, self.i18n, channel=self.chat.is_channel)

    def _show_rows(self):
        self.view.show_rows([self._label(person) for person in self.shown.people], self._nobody())
        self._update_write()

    def _fill(self, new=None):
        """The people of *shown* on screen: all of them, or only the *new*
        ones below the rows already there, which keep their selection."""
        people = self.shown.people
        if new is not None and len(new) < len(people):
            if new:
                self.view.append_rows([self._label(person) for person in new])
        else:
            self._show_rows()
        self._tell(summary(self.shown, self.i18n) if people else self._nobody())

    def selected(self):
        index, people = self.view.selected_index(), self.shown.people
        return people[index] if 0 <= index < len(people) else None

    def selection_changed(self):
        self._update_write()
        if 0 <= self.view.selected_index() == len(self.shown.people) - 1:
            self.load_more()

    def _update_write(self):
        self.view.enable_write("write" in self.commands(self.selected()))

    # ── commands ──────────────────────────────────────────────────────────

    def commands(self, person):
        if person is None:
            return ()
        service = self.service
        _raw, group = service.channel_records(self.chat.key)
        return person_commands(
            person, own_user_id=service.own_user_id,
            can_add=person.kind == USER and self.panel._can_add_contact(service.member_identity(person.sender())),
            removable=(person.key not in self._removing
                       and can_remove(person, group.get("status"), service.own_user_id)),
            can_block=self.kind == "supergroup")

    def _command_label(self, command):
        return self._command_text(command).replace("&", "")

    def _command_text(self, command):
        i18n = self.i18n
        match command:
            case "write":
                return i18n.t("telegram_people_write")
            case "profile":
                return i18n.t("telegram_profile")
            case "copy_name":
                return i18n.t("telegram_people_copy_name")
            case "copy_username":
                return i18n.t("telegram_copy_username")
            case "add_contact":
                return i18n.t("add_contact")
            case "remove":
                return (i18n.t("telegram_people_remove_channel") if self.chat.is_channel
                        else i18n.t("remove_member"))
            case "block":
                return i18n.t("telegram_people_block")

    def show_menu(self):
        person = self.selected()
        commands = self.commands(person)
        if not commands:
            self._say(self._label(person) if person else self._nobody())
            return
        labels = {command: self._command_label(command) for command in commands}
        if main := main_command(commands):
            labels[main] = f"{labels[main]} ({self.i18n.t('shortcut_key_enter')})"
        chosen = self._ask(lambda: self.view.popup(labels.items()))
        # Rows may have changed while the menu was open: it was for this person.
        if chosen and self.alive():
            self._run(chosen, person)

    def run_main(self):
        person = self.selected()
        command = main_command(self.commands(person))
        if command:
            self._run(command, person)
        else:
            self._say(self._label(person) if person else self._nobody())

    def write(self):
        person = self.selected()
        if "write" in self.commands(person):
            self._run("write", person)

    def _run(self, command, person):
        match command:
            case "write":
                self._write(person)
            case "profile":
                self._profile(person)
            case "copy_name":
                self.panel._copy_to_clipboard(person.name)
            case "copy_username":
                self.panel._copy_to_clipboard(person.mention)
            case "add_contact":
                self._ask(lambda: self.panel._add_contact(
                    lambda: self.service.member_identity(person.sender()), parent=self.view))
            case "remove" | "block":
                self._take_out(person, block=command == "block")

    def _ask(self, show):
        """What *show*, opening a menu or a window over this one, gives."""
        self._asking = True
        try:
            with native_window():
                return show()
        finally:
            self._asking = False

    def _profile(self, person):
        profile = self.service.member_identity(person.sender())
        if profile is None:
            return

        role = role_label(person, self.i18n, channel=self.chat.is_channel)

        def show(info):
            self._ask(lambda: self.panel._open_person_info(profile.user_id, info, parent=self.view, note=role))

        if profile.user_id is None:
            lines = filter(None, (*profile_lines(self.i18n, profile, {}), role))
            self._ask(lambda: show_profile_text(self.view, self.i18n.t("telegram_profile"), list(lines)))
            return
        request = self.service.request({"@type": "getUserFullInfo", "user_id": profile.user_id})
        self.panel._after_operation(request, show, valid=lambda: self.alive() and not self._asking,
                                    fallback=lambda: show({}))

    def _write(self, person):
        if self._opening or self.panel._people_cannot_write(self.opened_from):
            return
        self._opening = True
        request = self.service.request({"@type": "createPrivateChat", "user_id": person.sender_id, "force": False})

        def opened(raw):
            self._opening = False
            chat = self.service.remember_chat(raw)
            if chat is None:
                failed()
            elif not self._asking:
                self.write_to = chat
                self.view.finish()

        def failed():
            self._opening = False
            self._say(self.i18n.t("telegram_action_failed"))

        self.panel._after_operation(request, opened, valid=self.alive, fallback=failed)

    def _take_out(self, person, *, block):
        i18n, service = self.i18n, self.service
        command = "block" if block else "remove"
        if person.kind == DELETED:
            question = i18n.t("telegram_people_remove_deleted")
        elif block:
            question = i18n.t("telegram_people_block_confirm")
        else:
            question = i18n.t("telegram_people_remove_confirm")
        # The whole row: two people may share a name.
        question = question.format(name=self._label(person), chat=self.chat_name())
        if not self._ask(lambda: self.view.confirm(question, self._command_label(command))) or not self.alive():
            return
        if command not in self.commands(person):  # a right lost while the question stood
            self._say(no_rights(person, i18n))
            return
        self._removing.add(person.key)
        self._say(i18n.t("telegram_people_removing"))
        name, fields = removal_request(person, block=block)
        request = service.chat_action(self.chat.key, name, **fields)

        # Said even when the window was closed meanwhile, so without *valid*.
        def removed(_result):
            self._removing.discard(person.key)
            self._forget(person)
            done = i18n.t("telegram_people_blocked") if block else i18n.t("telegram_people_removed")
            self._say(done.format(name=person.name))

        def failed():
            self._removing.discard(person.key)
            self._say(removal_failure(request.exception(), person, i18n))

        self.panel._after_operation(request, removed, fallback=failed)

    def _forget(self, person):
        """Take the removed *person* off the list."""
        if self.everyone is not self.shown:
            self.everyone.remove(person.key)
        index = self.shown.remove(person.key)
        if index < 0 or not self.alive():
            return
        self.view.remove_row(index, self._nobody())
        self.view.show_status(summary(self.shown, self.i18n) if self.shown.people else self._nobody())
        self._update_write()


class TelegramGroupMembersMixin:
    def _group_selection_is(self, view, key):
        if view in ("chats", "shared_chats"):
            return self._selection_is(view, key)
        chat = self._current_chat
        return bool(self.IsShownOnScreen() and self.messages_pane.IsShown() and chat and chat.key == key)

    def _on_group_members(self, view):
        service = self._service
        chat = self._chat_in_view(view)
        if (service is None or chat is None or not chat.has_membership
                or not service.can_view_group_members(chat.key)):
            return
        previous = wx.Window.FindFocus()
        write_to = self._browse_people(chat, view, self)
        self._after_window(service, previous, write_to)

    def _browse_people(self, chat, view, parent):
        """The people window over *parent*. Gives the chat the user chose to
        write to, if any."""
        kind, group_id = self._service.group_reference(chat.key)
        browser = PeopleBrowser(self, self._service, chat, kind, group_id, view)
        browser.browse(parent)
        return browser.write_to

    def _after_window(self, service, previous, write_to):
        """Where the user goes once a window opened from the panel is closed."""
        if self.IsBeingDeleted():
            return
        if self._service is not service:
            # The account was closed under the window: what had the focus is gone.
            if self.IsShownOnScreen():
                self.restore_focus()
        elif write_to is not None:
            self._write_to_person(write_to)
        else:
            restore_focus(previous)

    def _people_cannot_write(self, view):
        """Whether a recording keeps another chat from opening, which is said."""
        if view == "shared_chats":
            return not self.main_window.combined_chats_panel.can_show()
        if self._voice_pending():
            self.main_window.output(self.i18n.t(self._voice_busy_status()))
            return True
        return False

    def _write_to_person(self, chat):
        """Open *chat* with the message field focused, from whatever panel the
        people window was opened."""
        if not self.IsShownOnScreen():
            from main_window.content_panels import show_side_panel

            show_side_panel(self.main_window, "telegram_panel")
            self._schedule_chat_refresh()
        self._open_chat_preview(chat)
        if self._current_chat is not None and self._current_chat.key == chat.key:
            self._focus_composer()
