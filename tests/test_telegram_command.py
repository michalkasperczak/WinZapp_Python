from main_window import content_panels
from types import SimpleNamespace

from core.keyboard_shortcuts import SECTION
from ui.dialogs.shortcuts_tab import shortcuts_help_text


class _Panel:
    def __init__(self):
        self.shown = 0

    def on_show(self):
        self.shown += 1


def test_telegram_command_label_availability_and_execution(monkeypatch):
    command = content_panels.TELEGRAM_COMMAND
    panel = _Panel()
    window = type("Window", (), {"telegram_panel": panel})()
    calls = []
    monkeypatch.setattr(content_panels, "show_side_panel",
                        lambda target, name: calls.append((target, name)) or panel)
    assert command.label_key == "telegram_nav"
    assert command.help_key == "telegram_help_entry"
    assert command.available(window)
    assert command.execute(window) is panel
    assert calls == [(window, "telegram_panel")]
    assert panel.shown == 1
    assert not command.available(object())


def test_f1_help_shows_telegram_only_when_panel_exists():
    translator = SimpleNamespace(t=lambda key: key)
    base = SimpleNamespace(settings={SECTION: {}, "general": {}},
                           i18n=SimpleNamespace(t=lambda key: key, language="en-US"))
    assert "telegram_help_entry" not in shortcuts_help_text(base, translator)
    base.telegram_panel = object()
    help_text = shortcuts_help_text(base, translator)
    assert "telegram_nav\ntelegram_help_entry" in help_text
