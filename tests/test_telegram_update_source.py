from pathlib import Path
import runpy
import sys

import app_paths


CONFIG = Path(__file__).resolve().parents[1] / "client" / "config.py"


def test_telegram_preview_only_offers_fork_app_updates(tmp_path, monkeypatch):
    monkeypatch.setattr(app_paths, "_outer_exe_dir", lambda: str(tmp_path))
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setenv("WINZAPP_GITHUB_REPO", "gabrielhhaber/WinZapp_Python")
    plain = runpy.run_path(str(CONFIG))
    assert plain["APP_UPDATE_REPO"] == plain["GITHUB_REPO"]

    telegram = tmp_path / "telegram"
    telegram.mkdir()
    (telegram / "application.json").write_text("{}", encoding="utf-8")
    preview = runpy.run_path(str(CONFIG))
    assert preview["GITHUB_REPO"] == plain["GITHUB_REPO"]
    assert preview["APP_UPDATE_REPO"] == "michalkasperczak/WinZapp_Python"
    assert preview["GITHUB_API_LATEST_RELEASE"].endswith(
        "/michalkasperczak/WinZapp_Python/releases"
    )
    assert preview["GITHUB_API_LATEST_STABLE_RELEASE"].endswith(
        "/michalkasperczak/WinZapp_Python/releases/latest"
    )
