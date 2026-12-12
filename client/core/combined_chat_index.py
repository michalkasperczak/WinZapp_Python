"""Exchange conversation list entries and open requests between account windows."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time
from uuid import uuid4

from core.combined_chats import CombinedChat
from telegram.models import ChatKey


class CombinedChatIndex:
    def __init__(self, registry, account_id):
        self.registry = registry
        self.account_id = account_id
        self._published = None
        self._snapshots = {}

    def _path(self, account_id, name):
        return Path(self.registry.data_dir_for(account_id)) / name

    @staticmethod
    def _write(path, value):
        import win32crypt

        encoded = json.dumps(value, ensure_ascii=False).encode("utf-8")
        encrypted = win32crypt.CryptProtectData(encoded, "WinZapp", None, None, None, 1)
        with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            try:
                handle.write(encrypted)
                handle.close()
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)

    @staticmethod
    def _read(path):
        import win32crypt

        try:
            encrypted = path.read_bytes()
            payload = win32crypt.CryptUnprotectData(encrypted, None, None, None, 1)[1]
            return json.loads(payload)
        except FileNotFoundError:
            return None
        except Exception:
            logging.warning("[accounts] Could not read the protected combined list")
            return None

    def publish(self, chats):
        rows = [row for row in chats if row.key.account_id == self.account_id]
        entries = [(row.key.provider, row.key.chat_id, row.title, row.timestamp, row.unread) for row in rows]
        # Keep the original entry layout readable by older account windows.
        pins = [(row.key.provider, row.key.chat_id, row.pin_rank) for row in rows if row.pin_rank is not None]
        marked = [(row.key.provider, row.key.chat_id) for row in rows if row.marked_unread]
        muted = [(row.key.provider, row.key.chat_id) for row in rows if row.muted]
        snapshot = (entries, pins, marked, muted)
        if self._published == snapshot:
            return
        path = self._path(self.account_id, "combined-chats.dpapi")
        self._write(path, {"account_id": self.account_id, "entries": entries, "pins": pins, "marked": marked,
                           "muted": muted})
        self._published = snapshot

    def invalidate(self):
        path = self._path(self.account_id, "combined-chats.dpapi")
        path.unlink(missing_ok=True)
        self._published = None

    def read_rows(self, accounts, label_for):
        for account in accounts:
            account_id = account["id"]
            if account_id == self.account_id:
                continue
            path = self._path(account_id, "combined-chats.dpapi")
            try:
                fingerprint = path.stat()
            except OSError:
                self._snapshots.pop(account_id, None)
                continue
            labels = {provider: label_for(account, provider) for provider in ("whatsapp", "telegram")}
            stamp = (fingerprint.st_mtime_ns, fingerprint.st_size, labels)
            old_stamp, rows = self._snapshots.get(account_id, (None, ()))
            if stamp != old_stamp:
                rows = tuple(self._read_account_rows(path, account_id, labels))
                self._snapshots[account_id] = (stamp, rows)
            yield from rows

    def _read_account_rows(self, path, account_id, labels):
        data = self._read(path)
        if not isinstance(data, dict) or data.get("account_id") != account_id:
            return
        entries = data.get("entries")
        if not isinstance(entries, list):
            return
        pins = self._read_pin_ranks(account_id, data.get("pins"))
        marked = set()
        if isinstance(data.get("marked"), list):
            for entry in data["marked"]:
                try:
                    provider, chat_id = entry
                    marked.add(ChatKey(provider, account_id, chat_id))
                except (TypeError, ValueError):
                    continue
        muted = self._read_muted(account_id, data.get("muted"))
        for entry in entries:
            try:
                provider, chat_id, title, timestamp, unread = entry
                key = ChatKey(provider, account_id, chat_id)
                if not title.strip() or type(timestamp) is not int or type(unread) is not int:
                    continue
                yield CombinedChat(key, title, labels[provider], timestamp, unread,
                                   cached=True, pin_rank=pins.get(key), marked_unread=key in marked,
                                   muted=key in muted)
            except (TypeError, ValueError, AttributeError):
                continue

    @staticmethod
    def _read_pin_ranks(account_id, entries):
        ranks = {}
        if isinstance(entries, list):
            for entry in entries:
                try:
                    provider, chat_id, rank = entry
                    if type(rank) is int and rank >= 0:
                        ranks[ChatKey(provider, account_id, chat_id)] = rank
                except (TypeError, ValueError):
                    continue
        return ranks

    @staticmethod
    def _read_muted(account_id, entries):
        muted = set()
        if isinstance(entries, list):
            for entry in entries:
                try:
                    provider, chat_id = entry
                    muted.add(ChatKey(provider, account_id, chat_id))
                except (TypeError, ValueError):
                    continue
        return muted

    def request_open(self, key, *, menu=False):
        self._write(self._path(key.account_id, "combined-open.dpapi"), {
            "account_id": key.account_id, "provider": key.provider, "chat_id": key.chat_id,
            "menu": menu, "expires_at": time() + 75,
        })

    def take_request(self):
        path = self._path(self.account_id, "combined-open.dpapi")
        claim = path.with_suffix(f".{uuid4().hex}.dpapi")
        try:
            os.replace(path, claim)
        except FileNotFoundError:
            return None
        try:
            value = self._read(claim)
        finally:
            claim.unlink(missing_ok=True)
        if not isinstance(value, dict) or value.get("account_id") != self.account_id:
            return None
        try:
            if value["expires_at"] >= time():
                return ChatKey(value["provider"], self.account_id, value["chat_id"]), value.get("menu") is True
        except (KeyError, TypeError, ValueError):
            pass
        return None
