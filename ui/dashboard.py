"""Dashboard: model listesi + ajan model atamaları (2 sekme)."""
from __future__ import annotations

import curses

from core.config import AGENT_ORDER
from core.model_manager import human_size, human_time
from ui.common import (
    safe_addstr, draw_header, draw_footer, wrap_text,
    key_eq, key_in, ENTER_KEYS, ESCAPE_KEYS,
    C_OK, C_WARN, C_ERR, C_ACCENT, C_DIM,
)

AGENT_LABELS = {
    "reviewer": "Reviewer",
    "developer": "Developer",
    "tester": "Tester",
}


class DashboardScreen:
    TAB_MODELS = 0
    TAB_AGENTS = 1
    AGENTS = AGENT_ORDER

    def __init__(self, app):
        self.app = app
        self.tab = self.TAB_MODELS
        self.idx = 0
        self.models: list[dict] = []
        # Model picker durumu (ajan ataması için)
        self.picker_open = False
        self.picker_idx = 0
        self.picker_models: list[str] = []
        self.picker_target: str | None = None

    def on_enter(self) -> None:
        self.models = self.app.model_manager.refresh()

    # --- draw ---------------------------------------------------------
    def draw(self) -> None:
        win = self.app.stdscr
        h, w = win.getmaxyx()
        draw_header(win, "◉  Dashboard", "Tab: geç   r: yenile   Esc: geri")
        self._draw_tabs(win, 1, w)

        if self.picker_open:
            self._draw_picker(win, h, w)
            return

        if self.tab == self.TAB_MODELS:
            self._draw_models(win, h, w)
        else:
            self._draw_agents(win, h, w)

    def _draw_tabs(self, win, y: int, w: int) -> None:
        x = 2
        tabs = [("1: Modeller", self.TAB_MODELS), ("2: Ajanlar", self.TAB_AGENTS)]
        for label, tid in tabs:
            active = tid == self.tab
            attr = (curses.color_pair(C_ACCENT) | curses.A_BOLD) if active \
                   else curses.color_pair(C_DIM)
            tag = f" ▸{label} " if active else f"  {label} "
            safe_addstr(win, y, x, tag, attr)
            x += len(tag) + 1

    def _draw_models(self, win, h: int, w: int) -> None:
        err = self.app.model_manager.last_error
        if err:
            safe_addstr(win, 3, 2, "✗ Ollama API hatası:",
                        curses.color_pair(C_ERR) | curses.A_BOLD)
            for i, line in enumerate(wrap_text(err, w - 4)[:6]):
                safe_addstr(win, 4 + i, 4, line, curses.color_pair(C_ERR))
            draw_footer(win, "r yenile   Tab ajanlar   Esc geri")
            return

        if not self.models:
            safe_addstr(win, 3, 2,
                        "⚠ Hiç model algılanmadı. 'ollama pull <model>' deneyin.",
                        curses.color_pair(C_WARN))
            draw_footer(win, "r yenile   Esc geri")
            return

        safe_addstr(win, 3, 2, "● API:",
                    curses.color_pair(C_DIM) | curses.A_BOLD)
        safe_addstr(win, 3, 9, "bağlı",
                    curses.color_pair(C_OK) | curses.A_BOLD)
        refreshed = self.app.model_manager.last_refresh
        if refreshed:
            safe_addstr(win, 3, 20,
                        f"son: {refreshed.strftime('%H:%M:%S')}",
                        curses.color_pair(C_DIM) | curses.A_DIM)
        safe_addstr(win, 3, 45, f"{len(self.models)} model",
                    curses.color_pair(C_DIM))

        header_y = 5
        hattr = curses.A_BOLD | curses.color_pair(C_ACCENT)
        safe_addstr(win, header_y, 4, "MODEL", hattr)
        safe_addstr(win, header_y, 44, "BOYUT", hattr)
        safe_addstr(win, header_y, 56, "GÜNCELLEME", hattr)
        safe_addstr(win, header_y + 1, 0, "─" * (w - 1),
                    curses.color_pair(C_DIM) | curses.A_DIM)

        top = header_y + 2
        max_rows = h - top - 2
        for i, model in enumerate(self.models[:max_rows]):
            y = top + i
            selected = i == self.idx
            if selected:
                attr = curses.color_pair(C_ACCENT) | curses.A_BOLD
                safe_addstr(win, y, 0, " " * (w - 1),
                            curses.color_pair(C_ACCENT))
                marker = " ▶ "
            else:
                attr = 0
                marker = "   "
            safe_addstr(win, y, 2, marker, attr)
            safe_addstr(win, y, 5, str(model.get("name", "?"))[:38], attr)
            safe_addstr(win, y, 44, human_size(model.get("size", 0)), attr)
            safe_addstr(win, y, 56,
                        human_time(model.get("modified_at", "")), attr)

        draw_footer(win, "↑/↓ gezin   r yenile   Tab ajanlar   Esc geri")

    def _draw_agents(self, win, h: int, w: int) -> None:
        top = 3
        safe_addstr(win, top, 2,
                    "Ajan Atamaları — Space: aktif/pasif   m: model seç   "
                    "Dashboard'da kalıcı",
                    curses.color_pair(C_DIM) | curses.A_DIM)

        for i, name in enumerate(self.AGENTS):
            cfg = self.app.config.get(name)
            enabled = cfg.get("enabled", False)
            model = cfg.get("model", "") or "(atanmamış)"
            selected = i == self.idx
            y = top + 2 + i * 2
            if y + 1 >= h - 2:
                break
            if selected:
                attr = curses.color_pair(C_ACCENT) | curses.A_BOLD
                safe_addstr(win, y, 0, " " * (w - 1),
                            curses.color_pair(C_ACCENT))
                marker = " ▶ "
            else:
                attr = 0
                marker = "   "
            check = "[✓]" if enabled else "[ ]"
            check_attr = curses.color_pair(C_OK) if enabled \
                         else curses.color_pair(C_DIM)
            safe_addstr(win, y, 2, marker, attr)
            safe_addstr(win, y, 5, check, check_attr)
            safe_addstr(win, y, 9, f"{AGENT_LABELS[name]:<10}", attr)
            safe_addstr(win, y, 22, "→", attr)
            safe_addstr(win, y, 24, model[: w - 26], attr)
            if not enabled:
                safe_addstr(win, y + 1, 9,
                            "(pasif — pipeline'da çalıştırılmaz)",
                            curses.color_pair(C_DIM) | curses.A_DIM)

        # Alt bilgi
        enabled_agents = self.app.config.enabled_agents()
        enabled_count = len(enabled_agents)
        footer = (f"Aktif: {enabled_count} ajan   "
                  "Space toggle   m model   Tab geç   Esc geri")
        draw_footer(win, footer)
        if enabled_count == 0:
            safe_addstr(win, h - 3, 2,
                        "⚠ Hiç ajan aktif değil. En az bir ajanı açın.",
                        curses.color_pair(C_WARN) | curses.A_BOLD)
        elif not self.models:
            safe_addstr(win, h - 3, 2,
                        "⚠ Model listesi boş — m tuşu picker açamaz.",
                        curses.color_pair(C_WARN) | curses.A_DIM)

    def _draw_picker(self, win, h: int, w: int) -> None:
        target_label = AGENT_LABELS.get(self.picker_target or "", "?")
        safe_addstr(win, 2, 2, f"◈ {target_label} için model seç:",
                    curses.color_pair(C_OK) | curses.A_BOLD)
        for i, name in enumerate(self.picker_models):
            y = 4 + i
            if y >= h - 2:
                break
            selected = i == self.picker_idx
            if selected:
                attr = curses.color_pair(C_ACCENT) | curses.A_BOLD
                safe_addstr(win, y, 0, " " * (w - 1),
                            curses.color_pair(C_ACCENT))
                marker = " ▶ "
            else:
                attr = 0
                marker = "   "
            safe_addstr(win, y, 2, marker, attr)
            safe_addstr(win, y, 5, name, attr)
        draw_footer(win, "↑/↓   Enter seç   Esc iptal")

    # --- keys ---------------------------------------------------------
    def handle_key(self, key) -> None:
        from ui.main_window import MenuScreen

        if self.picker_open:
            self._handle_picker_keys(key)
            return

        if key_in(key, ESCAPE_KEYS):
            self.app.set_screen(MenuScreen(self.app))
            return
        if key_eq(key, "\t") or key_eq(key, curses.KEY_BTAB):
            self.tab = 1 - self.tab
            self.idx = 0
            return
        if key_in(key, ("1", "2")):
            ch = key if isinstance(key, str) else chr(key)
            self.tab = int(ch) - 1
            self.idx = 0
            return
        if key_eq(key, "r"):
            self.models = self.app.model_manager.refresh()
            return

        if self.tab == self.TAB_MODELS:
            self._handle_models_keys(key)
        else:
            self._handle_agents_keys(key)

    def _handle_models_keys(self, key) -> None:
        if key_in(key, (curses.KEY_UP, "k")):
            if self.models:
                self.idx = (self.idx - 1) % len(self.models)
        elif key_in(key, (curses.KEY_DOWN, "j")):
            if self.models:
                self.idx = (self.idx + 1) % len(self.models)

    def _handle_agents_keys(self, key) -> None:
        if key_in(key, (curses.KEY_UP, "k")):
            self.idx = (self.idx - 1) % len(self.AGENTS)
        elif key_in(key, (curses.KEY_DOWN, "j")):
            self.idx = (self.idx + 1) % len(self.AGENTS)
        elif key_eq(key, " "):
            name = self.AGENTS[self.idx]
            cfg = self.app.config.get(name)
            self.app.config.set(name, enabled=not cfg.get("enabled", False))
        elif key_eq(key, "m"):
            self._open_picker()

    def _open_picker(self) -> None:
        try:
            self.app.model_manager.refresh()
            names = self.app.model_manager.names()
        except Exception:
            names = []
        if not names:
            return
        name = self.AGENTS[self.idx]
        current = self.app.config.get(name).get("model", "")
        self.picker_models = names
        self.picker_target = name
        try:
            self.picker_idx = names.index(current)
        except ValueError:
            self.picker_idx = 0
        self.picker_open = True

    def _handle_picker_keys(self, key) -> None:
        if key_in(key, ESCAPE_KEYS):
            self.picker_open = False
            return
        if key_in(key, (curses.KEY_UP, "k")):
            self.picker_idx = (self.picker_idx - 1) % len(self.picker_models)
        elif key_in(key, (curses.KEY_DOWN, "j")):
            self.picker_idx = (self.picker_idx + 1) % len(self.picker_models)
        elif key_in(key, ENTER_KEYS):
            chosen = self.picker_models[self.picker_idx]
            if self.picker_target:
                self.app.config.set(self.picker_target, model=chosen)
            self.picker_open = False

    def on_event(self, event) -> None:
        pass