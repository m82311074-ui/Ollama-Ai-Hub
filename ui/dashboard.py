"""Dashboard: model listesi + ajan model atamaları (2 sekme)."""
from __future__ import annotations

import curses

from core.config import AGENT_ORDER
from core.model_manager import human_size, human_time
from ui.common import (
    safe_addstr, draw_header, draw_footer, wrap_text,
    key_eq, key_in, ENTER_KEYS, ESCAPE_KEYS,
    C_OK, C_WARN, C_ERR, C_ACCENT, C_DIM, is_ctrl_key,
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
        self.add_picker_open = False
        self.delete_target: str | None = None

    def on_enter(self) -> None:
        self.models = self.app.model_manager.refresh()

    # --- draw ---------------------------------------------------------
    def draw(self) -> None:
        win = self.app.stdscr
        h, w = win.getmaxyx()
        draw_header(win, "◉  Dashboard", "Tab: geç   r: yenile   Esc: geri")
        self._draw_tabs(win, 1, w)

        if self.delete_target:
            target = next((item for item in self.app.config.pipeline()
                           if item["id"] == self.delete_target), None)
            if target:
                label = AGENT_LABELS[target["role"]]
                safe_addstr(win, 4, 2,
                            f"{label} ({target['id']}) silinsin mi?",
                            curses.color_pair(C_WARN) | curses.A_BOLD)
                draw_footer(win, "Enter sil   Esc iptal")
            return
        if self.picker_open:
            self._draw_picker(win, h, w)
            return
        if self.add_picker_open:
            safe_addstr(win, 3, 2, "Eklenecek ajan türünü seçin:",
                        curses.color_pair(C_OK) | curses.A_BOLD)
            safe_addstr(win, 5, 4, "r  Reviewer    d  Developer    t  Tester",
                        curses.color_pair(C_DIM))
            draw_footer(win, "r/d/t seç   Esc iptal")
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
                    "Pipeline — u/d: sırala   Space: aktif/pasif   Ctrl+M/P: model",
                    curses.color_pair(C_DIM) | curses.A_DIM)

        agents = self.app.config.pipeline()
        if agents:
            self.idx %= len(agents)
        else:
            safe_addstr(win, top + 2, 4, "Ajan yok — A ile Reviewer/Developer/Tester ekle.",
                        curses.color_pair(C_WARN))
        visible = max(1, (h - top - 5) // 2)
        first = min(max(0, self.idx - visible + 1),
                    max(0, len(agents) - visible))
        for i, entry in enumerate(agents[first:first + visible], first):
            name = entry["id"]
            role = entry["role"]
            cfg = entry
            enabled = cfg.get("enabled", False)
            model = cfg.get("model", "") or "(atanmamış)"
            selected = i == self.idx
            y = top + 2 + (i - first) * 2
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
            label = AGENT_LABELS[role]
            number = (str(int(name.rsplit("-", 1)[-1]) + 1)
                      if "-" in name and name.rsplit("-", 1)[-1].isdigit()
                      else "1")
            safe_addstr(win, y, 9, f"{label} #{number:<7}", attr)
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
                  "A ekle   X sil   u/d sırala   Space aç/kapat   Ctrl+M/P model")
        draw_footer(win, footer)
        if enabled_count == 0:
            safe_addstr(win, h - 3, 2,
                        "⚠ Hiç ajan aktif değil. En az bir ajanı açın.",
                        curses.color_pair(C_WARN) | curses.A_BOLD)
        elif not self.models:
            safe_addstr(win, h - 3, 2,
                        "⚠ Model listesi boş — model seçici açılamaz.",
                        curses.color_pair(C_WARN) | curses.A_DIM)

    def _draw_picker(self, win, h: int, w: int) -> None:
        target = next((item for item in self.app.config.pipeline()
                       if item["id"] == self.picker_target), None)
        target_label = AGENT_LABELS.get(target["role"], "?") if target else "?"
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

        if self.add_picker_open:
            self._handle_add_picker(key)
            return
        if self.delete_target:
            self._handle_delete_confirmation(key)
            return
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
        agents = self.app.config.pipeline()
        if not agents:
            self.idx = 0
            if key_eq(key, "a"):
                self.add_picker_open = True
            return
        self.idx %= len(agents)
        if key_in(key, (curses.KEY_UP, "k")):
            self.idx = (self.idx - 1) % len(agents)
        elif key_in(key, (curses.KEY_DOWN, "j")):
            self.idx = (self.idx + 1) % len(agents)
        elif key_eq(key, " "):
            entry = agents[self.idx]
            self.app.config.set_pipeline_agent(
                entry["id"], enabled=not entry.get("enabled", False))
        elif is_ctrl_key(key, "m") or is_ctrl_key(key, "p"):
            self._open_picker()
        elif key_eq(key, "a"):
            self.add_picker_open = True
        elif key_eq(key, "x"):
            self.delete_target = agents[self.idx]["id"]
        elif key_eq(key, "[") or key_eq(key, "u"):
            self.idx = self.app.config.move_agent(self.idx, -1)
        elif key_eq(key, "]") or key_eq(key, "d"):
            self.idx = self.app.config.move_agent(self.idx, 1)

    def _open_picker(self) -> None:
        try:
            self.app.model_manager.refresh()
            names = self.app.model_manager.names()
        except Exception:
            names = []
        if not names:
            return
        agents = self.app.config.pipeline()
        if not agents:
            return
        entry = agents[self.idx]
        current = entry.get("model", "")
        self.picker_models = names
        self.picker_target = entry["id"]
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
                self.app.config.set_pipeline_agent(self.picker_target,
                                                   model=chosen)
            self.picker_open = False

    def _handle_add_picker(self, key) -> None:
        if key_in(key, ESCAPE_KEYS):
            self.add_picker_open = False
            return
        for shortcut, role in (("r", "reviewer"), ("d", "developer"),
                               ("t", "tester")):
            if key_eq(key, shortcut):
                added = self.app.config.add_agent(role)
                self.idx = next(i for i, item in enumerate(
                    self.app.config.pipeline()) if item["id"] == added["id"])
                self.add_picker_open = False
                return

    def _handle_delete_confirmation(self, key) -> None:
        if key_in(key, ESCAPE_KEYS):
            self.delete_target = None
            return
        if key_in(key, ENTER_KEYS):
            target = self.delete_target
            if target:
                self.app.config.remove_agent(target)
                agents = self.app.config.pipeline()
                self.idx = min(self.idx, max(0, len(agents) - 1))
            self.delete_target = None

    def on_event(self, event) -> None:
        pass
