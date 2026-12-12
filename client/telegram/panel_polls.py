"""Read and vote in the poll of a Telegram message."""

from __future__ import annotations

from types import SimpleNamespace

from .modal_windows import is_open, show_modal
from .panel_dialogs import restore_focus
from .panel_message_actions import message_identity
from .polls import poll_from_td, vote_refusal

#: Telegram lists the voters of an option fifty at a time.
_VOTERS_PAGE, _VOTERS_LIMIT = 50, 2000


def poll_voters(request, poll, own_user_id):
    """Everyone's vote, as WhatsApp's window of votes takes it. For a thread of its own."""
    found = {}
    for number, option in enumerate(poll.options):
        offset = 0
        while option.votes != 0 and offset < _VOTERS_LIMIT:
            page = request(option_id=number, offset=offset, limit=_VOTERS_PAGE).result(timeout=30)
            voters = page.get("voters") or ()
            for voter in voters:
                sender = voter.get("voter_id") or {}
                vote = found.setdefault(tuple(sorted(sender.items())), {
                    "sender": sender, "mine": sender.get("user_id") == own_user_id, "localIds": []})
                vote["localIds"].append(number)
            offset += len(voters)
            if not voters or offset >= int(page.get("total_count") or 0):
                break
    return {"voters": list(found.values()),
            "options": [{"localId": number, "name": option.text} for number, option in enumerate(poll.options)]}


class TelegramPollsMixin:
    def _open_poll(self, message=None):
        from .poll_dialog import TelegramPollDialog

        service = self._service
        message = self._selected_message() if message is None else message
        if service is None or message is None or message.poll is None:
            return
        control = self.messages_list

        def request(operation, **fields):
            return service.message_action(message.key, message.message_id, operation, **fields)

        def here():
            return is_open(dialog)

        def reload(shown, failed=lambda: None):
            def received(raw):
                poll = poll_from_td(raw.get("content") or {})
                shown(poll) if poll is not None else failed()

            self._after_operation(request("getMessage"), received, valid=here, fallback=failed)

        def vote(answers, done):
            def cast(poll):
                numbers = [number for number, option in enumerate(poll.options) if option.key in answers]
                problem = vote_refusal(poll) or ("" if len(numbers) == len(answers) else "telegram_poll_changed")
                if problem:
                    done(poll, problem)
                    return
                self._after_operation(request("setPollAnswer", option_ids=numbers),
                                      lambda _: reload(done, lambda: done(poll)), valid=here,
                                      fallback=lambda: done(None))

            # Telegram takes the place of an option in the poll, and that may have just changed.
            reload(cast, lambda: done(None))

        def show_voters(parent, poll):
            from ui.dialogs.poll_voters_dialog import PollVotersDialog

            window = SimpleNamespace(
                i18n=self.i18n, speak_output=SimpleNamespace(output=self.main_window.output),
                fetch_poll_voters=lambda _: poll_voters(
                    lambda **fields: request("getPollVoters", **fields), poll, service.own_user_id))
            with PollVotersDialog(parent, window, {}, service.member_name) as voters:
                show_modal(voters)

        with TelegramPollDialog(self, message.poll, vote, reload, show_voters) as dialog:
            show_modal(dialog)
        if self._selection_is("messages", *message_identity(message)):
            restore_focus(control)
