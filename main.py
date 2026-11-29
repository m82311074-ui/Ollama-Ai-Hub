"""Ollama AI Hub — entry point."""
from __future__ import annotations

import curses
import locale
import os
import sys
from pathlib import Path

from core.config import AppConfig
from core.ollama_client import OllamaClient
from core.model_manager import ModelManager
from database.history import HistoryStore
from ui.main_window import App


_TURKISH = "çğıöşüÇĞİÖŞÜ"


def _project_root() -> Path:
    return Path(__file__).resolve().parent


def _is_utf8() -> bool:
    try:
        enc = locale.getpreferredencoding(False) or ""
        _TURKISH.encode(enc)
        return True
    except (UnicodeError, LookupError):
        return False


def _setup_locale() -> None:
    for loc in ("C.UTF-8", "C.utf8", "en_US.UTF-8", "en_US.utf8",
                "tr_TR.UTF-8", "tr_TR.utf8", ""):
        try:
            locale.setlocale(locale.LC_ALL, loc)
        except locale.Error:
            continue
        if _is_utf8():
            return
    os.environ["LC_ALL"] = "C.UTF-8"
    os.environ["LANG"] = "C.UTF-8"
    try:
        locale.setlocale(locale.LC_ALL, "C.UTF-8")
    except locale.Error:
        pass


def _write_diagnostic() -> None:
    try:
        log = Path.home() / ".local" / "share" / "ollama-ai-hub" / "startup.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("w", encoding="utf-8") as f:
            f.write(f"locale   = {locale.setlocale(locale.LC_ALL)!r}\n")
            f.write(f"encoding = {locale.getpreferredencoding(False)!r}\n")
            f.write(f"utf8_ok  = {_is_utf8()}\n")
            f.write(f"TERM     = {os.environ.get('TERM', '?')!r}\n")
            f.write(f"LANG     = {os.environ.get('LANG', '?')!r}\n")
            f.write(f"LC_ALL   = {os.environ.get('LC_ALL', '?')!r}\n")
    except Exception:
        pass


def _main(stdscr) -> None:
    client = OllamaClient()
    manager = ModelManager(client)
    history = HistoryStore()
    config = AppConfig(_project_root() / "config.json")
    App(stdscr, client, manager, history, config).run()


def main() -> int:
    _setup_locale()
    _write_diagnostic()
    try:
        curses.wrapper(_main)
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())