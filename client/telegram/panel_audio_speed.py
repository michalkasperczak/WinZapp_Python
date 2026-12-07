"""Telegram BASS tempo control with WinZapp's existing audio speed setting."""

from __future__ import annotations

from core.playback_controls import shown


SPEED_STEPS = (1.0, 1.5, 2.0)
SPEED_LABELS = ("telegram_speed_normal", "telegram_speed_one_half", "telegram_speed_double")


def configured_speed(settings):
    value = settings.get("audio_playback", {}).get("audio_default_speed", 1.0)
    try:
        return SPEED_STEPS.index(float(value))
    except (ValueError, TypeError):
        return 0


def open_speed_stream(path, speed, file_stream, tempo_effect):
    source = stream = None
    try:
        source = file_stream(file=str(path), decode=True)
        stream = tempo_effect(source)
        stream.tempo = (speed - 1.0) * 100
        return stream, source
    except Exception:
        for channel in (stream, source):
            if channel is not None:
                try:
                    channel.free()
                except Exception:
                    pass
        return file_stream(file=str(path)), None


class TelegramAudioSpeedMixin:
    def _speed_index(self):
        if self._playback is not None and self._playback.speed_index is not None:
            return self._playback.speed_index
        return configured_speed(self.main_window.settings)

    def _speed_available(self):
        return bool(self._playback and self._playback.source is not None)

    def _speed_button_visible(self):
        return self._speed_available() and shown(self.main_window.settings)[0]

    def _speed_label(self):
        return SPEED_LABELS[self._speed_index()]

    def _cycle_speed(self):
        self._set_speed((self._speed_index() + 1) % len(SPEED_STEPS))

    def _decrease_speed(self):
        self._set_speed(max(0, self._speed_index() - 1))

    def _increase_speed(self):
        self._set_speed(min(len(SPEED_STEPS) - 1, self._speed_index() + 1))

    def _set_speed(self, index):
        if not self._speed_available():
            return
        speed = SPEED_STEPS[index]
        if index != self._speed_index():
            try:
                self._playback.stream.tempo = (speed - 1.0) * 100
            except Exception:
                self._set_status("telegram_action_failed")
                return
            self._playback.speed_index = index
            self.main_window.settings.setdefault("audio_playback", {})["audio_default_speed"] = speed
            self.main_window.save_settings()
            self._refresh_action_buttons()
        self.main_window.output(self.i18n.t(SPEED_LABELS[index]))
