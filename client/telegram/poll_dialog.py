"""The window of a Telegram poll, after WhatsApp's (ui/dialogs/poll_dialog.py).

What it does with Telegram comes from panel_polls.py.
"""

from __future__ import annotations

import wx

from ui.conversation_panel.formatting import FormattingMixin
from ui.dialogs.labelled_control import add_labelled

from .polls import option_order, option_text, poll_details, vote_refusal, vote_result

#: The votes are asked for again this often while the window is open.
_REFRESH_MS = 3000


class TelegramPollDialog(wx.Dialog):
    """*vote(answers, done)* votes for the options with these keys and calls
    done(poll), done(poll, problem) with the string that says why it did not,
    or done(None); *reload(shown)* calls shown(poll); *show_voters(dialog)*."""

    def __init__(self, panel, poll, vote, reload, show_voters):
        self._panel = panel
        self._i18n = i18n = panel.i18n
        self._vote_for, self._show_voters = vote, show_voters
        self._poll = poll
        self._rows = []  # The keys of the options, as they stand.
        self._sending = self._filling = False
        super().__init__(panel, title=i18n.t("poll_dialog_title"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        sizer = wx.BoxSizer(wx.VERTICAL)
        self._details = add_labelled(self, sizer, i18n.t("poll_dialog_question_label"), lambda: wx.TextCtrl(
            self, size=(420, 120), style=wx.TE_READONLY | wx.TE_MULTILINE))
        refusal = vote_refusal(poll)
        # The window opens here, so this is heard before a vote.
        label = [i18n.t(key).rstrip(".") for key in (
            "poll_inline_options_label", "" if poll.anonymous else "telegram_poll_public",
            "telegram_poll_once" if poll.once and not refusal else "") if key]
        self._list = add_labelled(self, sizer, ". ".join(label), lambda: wx.ListCtrl(
            self, size=(420, 180), style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER), 1)
        self._list.EnableCheckBoxes(True)
        self._list.InsertColumn(0, "", width=400)
        self._status = wx.StaticText(self, label="")
        sizer.Add(self._status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self._vote = wx.Button(self, label=i18n.t("poll_vote_button"))
        self._vote.Bind(wx.EVT_BUTTON, self._on_vote)
        self._retract = wx.Button(self, label=i18n.t("telegram_poll_retract"))
        self._retract.Bind(wx.EVT_BUTTON, self._on_retract)
        self._retract.Show(not poll.once)
        self._voters = wx.Button(self, label=i18n.t("poll_voters_button"))
        self._voters.Bind(wx.EVT_BUTTON, self._on_voters)
        self._voters.Show(not poll.anonymous)
        close = wx.Button(self, wx.ID_CANCEL, label=i18n.t("close"))
        for button in (self._vote, self._retract, self._voters, close):
            buttons.Add(button, 0, wx.ALL, 5)
        sizer.Add(buttons, 0, wx.ALIGN_CENTER | wx.ALL, 4)
        self.SetSizerAndFit(sizer)
        self.SetMinSize(self.GetSize())
        self.show(poll)
        self._status.SetLabel(i18n.t(refusal) if refusal else "")
        self._list.Bind(wx.EVT_LIST_ITEM_CHECKED, self._on_ticked)
        self._list.Bind(wx.EVT_LIST_ITEM_UNCHECKED, self._on_ticked)
        self._list.SetFocus()
        self.CentreOnParent()
        self._timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda event: self._sending or reload(self.show), self._timer)
        self._timer.Start(_REFRESH_MS)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)

    def _on_destroy(self, event):
        if event.GetEventObject() is self:
            self._timer.Stop()
        event.Skip()

    def show(self, poll, *, ticks=False):
        """Show the poll as it is now. The rows keep their places, and their
        ticks, the user's choice, unless *ticks*. What has the focus keeps its
        text: a screen reader would read it out again at every vote."""
        self._poll = poll
        details = poll_details(self._i18n, poll, FormattingMixin._format_date(self._panel, poll.closes))
        if details != self._details.GetValue() and not self._details.HasFocus():
            place = self._details.GetInsertionPoint()
            self._details.SetValue(details)
            self._details.SetInsertionPoint(min(place, self._details.GetLastPosition()))
        numbers = {poll.options[number].key: number for number in option_order(poll)}
        first = not self._rows
        self._filling = True
        self._list.Freeze()
        try:
            place = max(0, self._list.GetFocusedItem())
            for row in reversed(range(len(self._rows))):
                if self._rows[row] not in numbers:
                    del self._rows[row]
                    self._list.DeleteItem(row)
            for row, key in enumerate(self._rows):
                text = option_text(self._i18n, poll, numbers[key])
                heard = self._list.HasFocus() and self._list.GetFocusedItem() == row and not ticks
                if not heard and self._list.GetItemText(row) != text:
                    self._list.SetItemText(row, text)
                if ticks:
                    self._list.CheckItem(row, poll.options[numbers[key]].chosen)
            for key, number in numbers.items():
                if key not in self._rows:
                    row = self._list.InsertItem(len(self._rows), option_text(self._i18n, poll, number))
                    self._rows.append(key)
                    self._list.CheckItem(row, first and poll.options[number].chosen)
            if self._rows and self._list.GetFirstSelected() == wx.NOT_FOUND:
                place = min(place, len(self._rows) - 1)
                self._list.Focus(place)
                self._list.Select(place)
        finally:
            self._list.Thaw()
            self._filling = False

    def _answers(self):
        return [key for row, key in enumerate(self._rows) if self._list.IsItemChecked(row)]

    def _say(self, text):
        self._status.SetLabel(text)
        self._panel.main_window.output(text, interrupt=True)

    def _refused(self):
        refusal = vote_refusal(self._poll)
        if refusal:
            self._say(self._i18n.t(refusal))
        return bool(refusal)

    def _on_ticked(self, event):
        event.Skip()
        if self._filling:
            return
        if self._refused():
            self.show(self._poll, ticks=True)
        elif not self._poll.multiple and self._list.IsItemChecked(event.GetIndex()):
            self._filling = True
            for row in range(len(self._rows)):
                if row != event.GetIndex() and self._list.IsItemChecked(row):
                    self._list.CheckItem(row, False)
            self._filling = False

    def _on_vote(self, event):
        answers = self._answers()
        if not self._refused():
            if answers or self._poll.answered:
                self._cast(answers)
            else:
                self._say(self._i18n.t("telegram_poll_choose"))

    def _on_retract(self, event):
        if not self._refused():
            if self._poll.answered:
                self._cast([])
            else:
                self._say(self._i18n.t("telegram_poll_not_voted"))

    def _on_voters(self, event):
        if self._poll.can_list_voters:
            self._show_voters(self, self._poll)
        else:
            self._say(self._i18n.t("telegram_poll_votes_hidden"))

    def _cast(self, answers):
        if self._sending:
            self._say(self._i18n.t("poll_vote_sending"))
            return
        self._sending = True
        self._status.SetLabel(self._i18n.t("poll_vote_sending"))

        def done(poll, problem=""):
            self._sending = False
            if poll is not None:
                self.show(poll, ticks=not problem)
                self._say(self._i18n.t(problem) if problem else vote_result(self._i18n, poll, answers))
            else:
                self._say(self._i18n.t("poll_vote_failed"))

        self._vote_for(answers, done)
