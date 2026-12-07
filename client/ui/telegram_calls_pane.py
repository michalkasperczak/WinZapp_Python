"""The native Calls lists inside the Telegram panel."""

from __future__ import annotations

import wx

from core.call_log import CALL_TABS, TAB_ALL
from telegram.list_rows import focus_row, focused_index, sync_rows


class TelegramCallsPane(wx.Panel):
    def __init__(self, owner, accessible_rows):
        super().__init__(owner, name=owner.i18n.t("telegram_call_history"))
        self.owner = owner
        self.lists = {}
        self.labels = {}
        self.accessibles = {}
        self.rows = {tab: [] for tab in CALL_TABS}
        self.notebook = wx.Notebook(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.notebook, 1, wx.EXPAND | wx.ALL, 5)
        for tab in CALL_TABS:
            label = self.list_label(tab)
            page = wx.Panel(self.notebook)
            page_sizer = wx.BoxSizer(wx.VERTICAL)
            heading = wx.StaticText(page, label=label)
            control = wx.ListCtrl(page, style=wx.LC_REPORT | wx.LC_SINGLE_SEL, name=label)
            control.InsertColumn(0, label, width=600)
            accessible = accessible_rows(label, lambda key=tab: self.rows[key], lambda row: row.label)
            control.SetAccessible(accessible)
            control.Bind(wx.EVT_LIST_ITEM_ACTIVATED, owner._on_call_activated)
            control.Bind(wx.EVT_CONTEXT_MENU, lambda event: owner._on_context_menu("calls", event))
            control.Bind(wx.EVT_KEY_DOWN, lambda event: owner._list_key("calls", event))
            page_sizer.Add(heading, 0, wx.LEFT | wx.TOP, 5)
            page_sizer.Add(control, 1, wx.EXPAND | wx.ALL, 5)
            page.SetSizer(page_sizer)
            self.notebook.AddPage(page, self.tab_label(tab), select=(tab == TAB_ALL))
            self.lists[tab], self.labels[tab], self.accessibles[tab] = control, heading, accessible
        self.notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, owner._on_call_filter_changed)
        self.more = wx.Button(self, label=owner.i18n.t("telegram_call_history_more"))
        self.more.Bind(wx.EVT_BUTTON, lambda event: owner._run_action("calls", "more_calls"))
        sizer.Add(self.more, 0, wx.LEFT | wx.BOTTOM, 5)
        self.more.Hide()
        self.SetSizer(sizer)

    def list_label(self, tab):
        return self.owner.i18n.t(f"telegram_calls_list_{tab}")

    def tab_label(self, tab):
        return self.owner.i18n.t(f"calls_tab_{tab}")

    def current_tab(self):
        index = self.notebook.GetSelection()
        return CALL_TABS[index] if 0 <= index < len(CALL_TABS) else TAB_ALL

    def current_list(self):
        return self.lists[self.current_tab()]

    def selected_call(self):
        rows = self.rows[self.current_tab()]
        index = focused_index(self.current_list())
        return rows[index].message if 0 <= index < len(rows) else None

    def focus_list(self):
        control = self.current_list()
        focus_row(control, max(0, focused_index(control)), take_focus=True)

    def step_filter(self, direction):
        index = CALL_TABS.index(self.current_tab())
        self.notebook.SetSelection((index + direction) % len(CALL_TABS))

    def display_rows(self, tab, rows, *, more):
        previous, self.rows[tab] = self.rows[tab], rows
        sync_rows(self.lists[tab], previous, rows, fallback=0)
        if self.more.IsShown() != more:
            if not more and self.more.HasFocus():
                self.focus_list()
            self.more.Show(more)
            self.Layout()

    def reset(self):
        self.notebook.ChangeSelection(0)
        for tab, previous in self.rows.items():
            self.rows[tab] = []
            sync_rows(self.lists[tab], previous, [])
        self.more.Hide()

    def refresh_labels(self):
        self.SetName(self.owner.i18n.t("telegram_call_history"))
        self.more.SetLabel(self.owner.i18n.t("telegram_call_history_more"))
        for index, tab in enumerate(CALL_TABS):
            label = self.list_label(tab)
            self.notebook.SetPageText(index, self.tab_label(tab))
            self.labels[tab].SetLabel(label)
            self.accessibles[tab].label = label
            self.lists[tab].SetName(label)
            self.lists[tab].SetColumn(0, self.owner._list_column(label))
