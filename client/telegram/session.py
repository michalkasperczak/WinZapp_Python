"""Per-account TDLib database directory and DPAPI protected database key."""

from __future__ import annotations

import base64
import os
from pathlib import Path


class TelegramSession:
    def __init__(self, account_dir: str | Path):
        self.root = Path(account_dir) / "telegram"
        self.database_dir = self.root / "db"
        self.files_dir = self.root / "files"
        self.key_file = self.root / "database-key.dpapi"

    def encryption_key(self) -> str:
        """Return base64 for TDLib's JSON bytes field, never the clear key on disk."""
        if os.name != "nt":
            raise RuntimeError("Telegram session storage currently requires Windows DPAPI")
        import win32crypt

        self.database_dir.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        if self.key_file.exists():
            protected = self.key_file.read_bytes()
            key = win32crypt.CryptUnprotectData(protected, None, None, None, 0)[1]
        else:
            key = os.urandom(32)
            protected = win32crypt.CryptProtectData(key, "WinZapp Telegram database", None, None, None, 0)
            with self.key_file.open("xb") as stream:
                stream.write(protected)
        return base64.b64encode(key).decode("ascii")


def tdlib_parameters(*, api_id: int, api_hash: str, language: str,
                     app_version: str, session: TelegramSession) -> dict:
    if api_id <= 0 or not api_hash.strip():
        raise ValueError("Telegram API ID and hash are required")
    return {
        "@type": "setTdlibParameters",
        "use_test_dc": False,
        "database_directory": str(session.database_dir),
        "files_directory": str(session.files_dir),
        "database_encryption_key": session.encryption_key(),
        "use_file_database": True,
        "use_chat_info_database": True,
        "use_message_database": True,
        "use_secret_chats": False,
        "api_id": api_id,
        "api_hash": api_hash,
        "system_language_code": language or "en",
        "device_model": "WinZapp for Windows",
        "system_version": "",
        "application_version": app_version,
    }
