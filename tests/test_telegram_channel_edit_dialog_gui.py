"""The channel edit dialog and the emoji checklist as real native controls.

CI only (wxgui): never on an NVDA user's desktop. WhatsApp's channel dialog is
shared with Telegram's, so WhatsApp's defaults are checked here too.
"""
import pytest
import wx

from core.i18n import I18n
from telegram.channel_info import ChannelSettings
from telegram.panel_channels import reaction_options
from telegram.panel_dialogs import Choice, TelegramChoiceDialog
from tests.conftest import destroy_now, hidden_frame
from ui.dialogs.channels import ChannelEditDialog

pytestmark = pytest.mark.wxgui


@pytest.fixture
def frame(wx_app):
    frame = hidden_frame()
    frame.settings = {"general": {"language": "en-US"}}
    frame.i18n = I18n(frame)
    yield frame
    destroy_now(frame)


def reaction_labels(dialog):
    return [dialog._reactions.GetString(index) for index in range(dialog._reactions.GetCount())]


def test_whatsapp_keeps_its_three_reaction_settings_and_no_extra_options(frame):
    i18n = frame.i18n
    dialog = ChannelEditDialog(frame, i18n, "Edit", "News", "Daily")
    try:
        assert reaction_labels(dialog) == [i18n.t(key) for key in ChannelEditDialog.REACTION_KEYS]
        assert dialog.values() == ("News", "Daily", "ALL", None)
        dialog._reactions.SetSelection(1)
        assert dialog.values()[2] == "BASIC"
        dialog._reactions.SetSelection(2)
        assert dialog.values()[2] == "NONE"
        assert dialog.options == [] and dialog.option_values() == []
        assert not dialog._admin_profiles.IsShown()
    finally:
        dialog.Destroy()
    dialog = ChannelEditDialog(frame, i18n, "Edit", "News", "", "NONE", False)
    try:
        assert dialog.values() == ("News", "", "NONE", False)
    finally:
        dialog.Destroy()


def test_telegram_starts_on_the_current_list_and_gives_back_its_checkboxes(frame):
    i18n = frame.i18n
    before = ChannelSettings("News", "Daily", "some", ("👍",), True, False, 0, True)
    options = reaction_options(i18n, before)
    dialog = ChannelEditDialog(frame, i18n, "Edit", before.title, before.description, "keep", None,
                               limits=(128, 255), reaction_options=options,
                               options=((i18n.t("telegram_channel_sign_messages"), True),
                                        (i18n.t("telegram_channel_show_authors"), False)))
    try:
        assert reaction_labels(dialog) == [label for _, label in options]
        assert reaction_labels(dialog)[0] == i18n.t("telegram_channel_reactions_all_unpaid")
        assert dialog._reactions.GetSelection() == 1
        assert dialog.values() == ("News", "Daily", "keep", None)
        assert [option.GetLabel() for option in dialog.options] == [
            i18n.t("telegram_channel_sign_messages"), i18n.t("telegram_channel_show_authors")]
        assert dialog.option_values() == [True, False]
        dialog.options[1].SetValue(True)
        assert dialog.option_values() == [True, True]
        dialog._reactions.SetSelection(0)
        assert dialog.values()[2] == "all"
        assert not dialog._admin_profiles.IsShown()
    finally:
        dialog.Destroy()


def test_the_emoji_checklist_starts_with_the_allowed_emoji_checked(frame):
    choices = [Choice("👍", "👍"), Choice("❤️", "❤️"), Choice("🔥", "🔥")]
    dialog = TelegramChoiceDialog(frame, "Reactions", "Reactions", choices, multiple=True, checked=("👍", "🔥"))
    try:
        assert isinstance(dialog.results, wx.CheckListBox)
        assert [dialog.results.IsChecked(index) for index in range(3)] == [True, False, True]
        assert dialog.selected_values() == ["👍", "🔥"]
    finally:
        dialog.Destroy()
    # A single choice list has nothing to check.
    dialog = TelegramChoiceDialog(frame, "Chats", "Chats", choices, checked=("👍",))
    try:
        assert not isinstance(dialog.results, wx.CheckListBox) and dialog.checked == set()
    finally:
        dialog.Destroy()
