# Building the WinZapp Telegram preview on Windows

The preview uses WinZapp 3.0.1.0 and TDLib 1.8.71. The TDLib source is pinned to [tdlib/td at `1b9efe84d6e9a2e2f6eadeeea32b0726d2b8c25d`](https://github.com/tdlib/td/tree/1b9efe84d6e9a2e2f6eadeeea32b0726d2b8c25d).

1. Follow [the Windows build guide](build-and-setup.md) for the existing WhatsApp runtimes and installer tools.
2. Register a Telegram API application for WinZapp. Save the API ID and hash as `api_id` and `api_hash` in a JSON file named `application.json` outside the checkout.
3. Point `WINZAPP_TELEGRAM_APP_CONFIG` at that file and `WINZAPP_TDJSON_DLL` at the matching 64-bit `tdjson.dll`. Run `uv run build-installer`.

The packaged app reads this application configuration locally. Testers sign in using their own phone number and the verification code Telegram sends. If Telegram requests a two-step verification password, enter it in WinZapp. Builds without the Telegram application configuration omit the Telegram entry points.

Existing WinZapp users should close all WinZapp windows and install the preview to the directory used by their existing installation. This lets WinZapp read its saved WhatsApp account from the existing data directory. The regular WhatsApp app uses its own linked-device session and can stay open.
