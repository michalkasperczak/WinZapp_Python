"""TDLib JSON C interface; never logs a payload or credential."""

from __future__ import annotations

import ctypes
import json
import sys
from pathlib import Path


class TdJsonUnavailable(RuntimeError):
    pass


def bundled_dll_path() -> Path:
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "telegram" / "native" / "tdjson.dll"
    return Path(__file__).parent / "native" / "tdjson.dll"


class _CtypesTdJson:
    def __init__(self, path: Path):
        library = ctypes.CDLL(str(path))
        library.td_create_client_id.argtypes = []
        library.td_create_client_id.restype = ctypes.c_int
        library.td_send.argtypes = [ctypes.c_int, ctypes.c_char_p]
        library.td_send.restype = None
        library.td_receive.argtypes = [ctypes.c_double]
        library.td_receive.restype = ctypes.c_char_p
        library.td_execute.argtypes = [ctypes.c_char_p]
        library.td_execute.restype = ctypes.c_char_p
        self.library = library

    def td_create_client_id(self):
        return self.library.td_create_client_id()

    def td_send(self, client_id, payload):
        self.library.td_send(client_id, payload)

    def td_receive(self, timeout):
        return self.library.td_receive(timeout)

    def td_execute(self, payload):
        return self.library.td_execute(payload)


class TdJsonTransport:
    """One TDLib client. Only one thread may call receive at a time."""

    def __init__(self, binding=None):
        try:
            self._binding = binding if binding is not None else _CtypesTdJson(bundled_dll_path())
            self.client_id = self._binding.td_create_client_id()
        except (OSError, AttributeError) as exc:
            raise TdJsonUnavailable("tdlib_missing_or_incompatible") from exc
        if self.client_id <= 0:
            raise TdJsonUnavailable("tdlib_client_failed")
        self.execute({"@type": "setLogVerbosityLevel", "new_verbosity_level": 0})

    @staticmethod
    def _encode(request: dict) -> bytes:
        return json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def send(self, request: dict) -> None:
        self._binding.td_send(self.client_id, self._encode(request))

    def receive(self, timeout: float = 0.25) -> dict | None:
        raw = self._binding.td_receive(timeout)
        if not raw:
            return None
        response = json.loads(raw)
        if response.get("@client_id") != self.client_id:
            return None
        return response

    def execute(self, request: dict) -> dict | None:
        raw = self._binding.td_execute(self._encode(request))
        return json.loads(raw) if raw else None
