"""Report a person, a bot or a message to Telegram's moderators.

``reportChat`` is a conversation: each answer asks for a reason, for a
comment or for messages until one says that the report was accepted. Any
reason may turn out to be the last, so the user is asked before each request
that carries one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import wx

from .modal_windows import is_on_top
from .models import ChatKey
from .panel_dialogs import Choice, choose, confirm


COMMENT_LIMIT = 1024

#: While a chat has one of these, TDLib takes the first, empty request for a
#: finished report of spam.
_SPAM_BARS = ("chatActionBarReportSpam", "chatActionBarReportAddBlock")


@dataclass(frozen=True)
class Report:
    key: ChatKey
    question: str                    # what the user is asked before anything is sent
    window: wx.Window                # the window it was started from
    message_ids: tuple[int, ...] = ()
    done: Callable | None = None     # called once Telegram has accepted it


class TelegramReportMixin:
    def _can_report_message(self, message):
        return bool(message is not None and message.message_id > 0 and not message.is_outgoing
                    and (self._properties_for(message) or {}).get("can_report_chat"))

    def _how_to_report(self, user_id, message=None) -> str:
        """What of a person can be reported: the "message" their window was
        opened from, their chat with "reasons" or as "spam", or nothing: of an
        ordinary chat Telegram would accept a report and do nothing with it."""
        if (message is not None and message.sender_id == user_id and not message.sender_is_chat
                and message.key.chat_id != user_id and self._can_report_message(message)):
            return "message"
        service = self._service
        raw, _ = service.channel_records(ChatKey("telegram", service.account_id, user_id))
        action_bar = (raw.get("action_bar") or {}).get("@type")
        if action_bar in _SPAM_BARS:
            return "spam"
        # An empty report of a bot one was invited to is about who invited.
        return "reasons" if raw.get("can_be_reported") and action_bar != "chatActionBarBotInvite" else ""

    def _report_person(self, user_id, name, message, window, done):
        how = self._how_to_report(user_id, message)
        if how == "message":
            self._report_message(message, window)
            return
        question = self.i18n.t("telegram_report_spam_confirm" if how == "spam" else "telegram_report_confirm")
        report = Report(ChatKey("telegram", self._service.account_id, user_id), question.format(name=name), window,
                        done=done)
        if not how:  # no longer, while the window was open
            self._set_status("telegram_command_unavailable_here", everywhere=True)
            done()
        elif how == "reasons":
            self._ask_for_reasons(report)
        elif self._confirm_report(report):
            self._send_report(report)

    def _report_message(self, message, window):
        service = self._service
        if service is None or not self._can_report_message(message):
            self._set_status("telegram_command_unavailable_here", everywhere=True)
            return
        name = service.sender_name(message) or self.i18n.t("unknown_contact")
        question = self.i18n.t("telegram_report_message_confirm").format(name=name)
        self._ask_for_reasons(Report(message.key, question, window, (message.message_id,)))

    def _ask_for_reasons(self, report):
        self.main_window.output(self.i18n.t("loading"))
        self._send_report(report)

    def _send_report(self, report, option_id="", reason="", comment=""):
        future = self._service.chat_action(report.key, "reportChat", option_id=option_id,
                                           message_ids=list(report.message_ids), text=comment)
        self._after_operation(future, lambda result: self._report_answered(report, result, reason),
                              fallback=lambda: self._set_status("telegram_action_failed", everywhere=True))

    def _report_answered(self, report, result, reason):
        kind = result.get("@type")
        if kind == "reportChatResultOk":
            self._set_status("telegram_reported", everywhere=True)
            if report.done is not None:
                report.done()
            return
        if kind == "reportChatResultMessagesRequired":
            self._set_status("telegram_report_needs_message", everywhere=True)
            return
        if not is_on_top(report.window):  # closed, or under another, while Telegram answered
            self._set_status("telegram_report_cancelled", everywhere=True)
            return
        service, t = self._service, self.i18n.t
        option_id, comment = "", ""
        if kind == "reportChatResultOptionRequired":
            title = result.get("title") or t("telegram_report_title")
            picked = choose(report.window, title, title, [Choice(option, option.get("text") or "")
                                                          for option in result.get("options") or ()],
                            results_first=True)
            if picked:
                option_id = picked[0].get("id") or ""
                reason = ", ".join(filter(None, (reason, picked[0].get("text"))))
            agreed = bool(picked)
        elif kind == "reportChatResultTextRequired":
            option_id = result.get("option_id") or ""
            comment = self._report_comment(report.window, optional=bool(result.get("is_optional")))
            agreed = comment is not None
        else:
            self._set_status("telegram_action_failed", everywhere=True)
            return
        agreed = agreed and self._confirm_report(report, reason, comment)
        if self._service is not service:
            return
        if agreed:
            self._send_report(report, option_id, reason, comment)
        else:
            self._set_status("telegram_report_cancelled", everywhere=True)

    def _report_comment(self, window, *, optional):
        """What the user writes to the moderators, None when cancelled."""
        while True:
            prompt = "telegram_report_comment_optional" if optional else "telegram_report_comment"
            comment = self._text_answer("telegram_report_title", prompt, parent=window, limit=COMMENT_LIMIT)
            if comment is None or comment.strip() or optional:
                return comment and comment.strip()
            self._set_status("telegram_report_comment_needed", everywhere=True)

    def _confirm_report(self, report, reason="", comment=""):
        t = self.i18n.t
        lines = [report.question]
        if reason:
            lines.append(t("telegram_report_reason_line").format(reason=reason))
        if comment:
            lines.append(t("telegram_report_comment_line").format(comment=comment))
        return confirm(report.window, "\n".join(lines), t("telegram_report_title"))
