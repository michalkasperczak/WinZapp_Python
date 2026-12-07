import base64
import json
import os
import sys

import pytest

from telegram.credentials import application_credentials
from telegram.session import TelegramSession, tdlib_parameters


def test_frozen_configuration_only_uses_the_bundled_application(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setenv("WINZAPP_TELEGRAM_API_ID", "99")
    monkeypatch.setenv("WINZAPP_TELEGRAM_API_HASH", "b" * 32)
    assert application_credentials() is None
    path = tmp_path / "telegram" / "application.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"api_id": 1234, "api_hash": "a" * 32}), encoding="utf-8")
    assert application_credentials() == (1234, "a" * 32)
    path.write_text(json.dumps({"api_id": 1234, "api_hash": "obviously invalid"}), encoding="utf-8")
    assert application_credentials() is None


def test_development_configuration_belongs_to_the_app_environment(monkeypatch):
    monkeypatch.setenv("WINZAPP_TELEGRAM_API_ID", "123")
    monkeypatch.setenv("WINZAPP_TELEGRAM_API_HASH", "a" * 32)
    assert application_credentials() == (123, "a" * 32)


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI only")
def test_session_key_persists_without_plaintext(tmp_path):
    session = TelegramSession(tmp_path)
    first = session.encryption_key()
    assert len(base64.b64decode(first)) == 32
    assert TelegramSession(tmp_path).encryption_key() == first
    assert base64.b64decode(first) not in session.key_file.read_bytes()
    parameters = tdlib_parameters(
        api_id=1234, api_hash="dummy-api-hash", language="pl",
        app_version="test", session=session)
    assert parameters["database_directory"] == str(tmp_path / "telegram" / "db")
    assert parameters["use_secret_chats"] is False
