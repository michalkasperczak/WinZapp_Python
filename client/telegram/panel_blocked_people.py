"""The people this account has blocked in Telegram, those without a chat included."""

from __future__ import annotations

import wx

from .block_list import BLOCK_LIST, sender_chat_id
from .modal_windows import any_open, is_on_top, show_modal
from .models import ChatKey
from .panel_dialogs import show_profile_text
from .panel_profiles import profile_lines
from .people import CHAT, USER, PeopleList, person_from_td, person_label
from .people_dialog import BlockedPeopleDialog


class BlockedPeople:
    """What the window (a BlockedPeopleDialog) shows and does."""

    def __init__(self, panel, service):
        self.panel, self.service, self.i18n = panel, service, panel.i18n
        self.people = PeopleList()
        self.view = None
        self.chat_to_open = None   # once the window is closed

    def browse(self):
        with BlockedPeopleDialog(self.panel, self) as view:
            self.view = view
            self.load_more()
            try:
                show_modal(view)
            finally:
                self.view = None

    def alive(self):
        return self.view is not None and self.panel._service is self.service

    def load_more(self):
        people = self.people
        if people.loading or not people.more:
            return
        people.loading, people.failed = True, False

        def received(result):
            people.loading = False
            senders = result.get("senders") or ()
            for sender in senders:
                self.service.store_block_update(sender_chat_id(sender), BLOCK_LIST)
            found = (person_from_td({"member_id": sender}, self.service.member_identity, self.service.user_type,
                                    self.i18n) for sender in senders)
            new = people.add(list(filter(None, found)), received=len(senders), total=result.get("total_count") or 0)
            if 0 < len(new) < len(people.people):
                self.view.append_rows([self._label(person) for person in new])
            elif new or not people.people:
                self._show_rows()
            self._tell(self._summary())

        def failed():
            people.loading, people.failed = False, True
            if not people.people:
                self._show_rows()
            self._tell(self.i18n.t("telegram_action_failed"))

        self.panel._after_operation(self.service.blocked_senders(people.offset), received, valid=self.alive,
                                    fallback=failed)

    def _label(self, person):
        return person_label(person, self.i18n, channel=False)

    def _nobody(self):
        """The row that stands in an empty list."""
        if self.people.loading:
            return self.i18n.t("loading")
        return self.i18n.t("telegram_action_failed" if self.people.failed else "telegram_blocked_nobody")

    def _summary(self):
        people = self.people
        if not people.people:
            return self._nobody()
        return self.i18n.t("telegram_people_shown").format(shown=len(people.people), total=people.total)

    def _show_rows(self):
        self.view.show_rows([self._label(person) for person in self.people.people], self._nobody())
        self.view.enable_commands(bool(self.people.people))

    def _tell(self, text):
        self.view.show_status(text)
        self.panel.main_window.output(text)

    def selected(self):
        index, people = self.view.selected_index(), self.people.people
        return people[index] if 0 <= index < len(people) else None

    def selection_changed(self):
        if 0 <= self.view.selected_index() == len(self.people.people) - 1:
            self.load_more()

    def show_person(self):
        person = self.selected()
        if person is not None and person.kind == USER:
            view = self.view
            self.panel._show_person(person.sender_id, lambda: is_on_top(view), parent=view,
                                    changed=lambda: self._forget_unblocked(person))
        elif person is not None and person.kind == CHAT:
            identity = self.service.member_identity(person.sender())
            show_profile_text(self.view, self.i18n.t("telegram_profile"), profile_lines(self.i18n, identity, {}))
        else:
            self.panel.main_window.output(self._label(person) if person else self._nobody())

    def open_chat(self):
        """Their chat, which no list of chats shows. Telegram is asked for
        one it has not told of: it loads only the latest chats by itself."""
        person, panel, service, view = self.selected(), self.panel, self.service, self.view
        if person is None:
            panel.main_window.output(self._nobody())
            return
        if panel._people_cannot_write("chats"):
            return

        key = ChatKey("telegram", service.account_id, person.sender_id)

        def found(raw):
            # Every person has a chat, but there may be no message in it.
            chat = None
            if raw.get("last_message"):
                service.remember_chat(raw)
                chat = service.chat(key)
            if chat is None:
                panel._set_status("telegram_blocked_no_chat", everywhere=True)
            else:
                self.chat_to_open = chat
                view.finish()

        raw, _ = service.channel_records(key)
        if raw.get("last_message"):
            found(raw)
            return
        request = ({"@type": "getChat", "chat_id": person.sender_id} if person.kind == CHAT else
                   {"@type": "createPrivateChat", "user_id": person.sender_id, "force": False})
        panel._after_operation(service.request(request), found, valid=lambda: is_on_top(view),
                               fallback=lambda: found({}))

    def unblock(self):
        person = self.selected()
        if person is None:
            self.panel.main_window.output(self._nobody())
        else:
            self.panel._change_block(person.sender(), person.name, False, self.view,
                                     lambda: self._forget_unblocked(person))

    def _forget_unblocked(self, person):
        if self.service.is_blocked(person.sender_id) or not self.alive():
            return
        index = self.people.remove(person.key)
        if index >= 0:
            self.view.remove_row(index, self._nobody())
            self.view.enable_commands(bool(self.people.people))
            self.view.show_status(self._summary())


class TelegramBlockedPeopleMixin:
    def _browse_blocked_people(self):
        if not self._can_open_group_dialog() or any_open():
            return
        service, previous = self._service, wx.Window.FindFocus()
        browser = BlockedPeople(self, service)
        browser.browse()
        chat = browser.chat_to_open
        if chat is not None and self._service is service and self._can_open_group_dialog():
            self._open_chat_preview(chat, after_open=self._focus_messages)
        else:
            self._after_window(service, previous, None)
