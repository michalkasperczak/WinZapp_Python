"""Read Telegram credentials supplied by the application's build."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path


def application_credentials() -> tuple[int, str] | None:
    try:
        if hasattr(sys, "_MEIPASS"):
            path = Path(sys._MEIPASS) / "telegram" / "application.json"
            values = json.loads(path.read_text(encoding="utf-8"))
            api_id, api_hash = int(values["api_id"]), values["api_hash"]
        else:
            api_id = int(os.environ.get("WINZAPP_TELEGRAM_API_ID", "0"))
            api_hash = os.environ.get("WINZAPP_TELEGRAM_API_HASH", "")
        if 0 < api_id < 2**31 and re.fullmatch(r"[a-fA-F0-9]{32}", api_hash):
            return api_id, api_hash
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None
