"""Application shell: main menu and event loop."""
from __future__ import annotations

import curses
import queue

from core.config import AppConfig
from core.ollama_client import OllamaClient
from core.model_manager import ModelManager
from database.history import HistoryStore
from ui.common import (
    init_colors, safe_addstr, draw_header, draw_footer,
    key_eq, key_in, ENTER_KEYS, ALT_ENTER, CTRL_M,
    C_OK, C_WARN, C_ERR, C_ACCENT, C_DIM,
)


class App:
    def __init__(self, stdscr, client: OllamaClient,
                 model_manager: ModelManager,
                 history: HistoryStore,
                 config: AppConfig):
        self.stdscr = stdscr
        self.client = client
        self.model_manager = model_manager
        self.history = history
        self.config = config
        self.events: queue.Queue = queue.Queue()
        self.running = True
        self.last_error: str | None = None
        self.screen = None
        init_colors()
        self.set_screen(MenuScreen(self))

    def set_screen(self, screen) -> None:
        self.screen = screen
        hook = getattr(screen, "on_enter", None)
        if callable(hook):
            hook()

    def quit(self) -> None:
        self.running = False

    def run(self) -> None:
        curses.curs_set(0)
        try:
            curses.nonl()  # CR (Enter) stays 13; LF (Ctrl+J) stays 10
        except curses.error:
            pass
        self.stdscr.timeout(60)
        self.stdscr.keypad(True)
        self.model_manager.refresh()

        while self.running:
            self._drain_events()
            self.stdscr.erase()
            try:
                self.screen.draw()
                if self.last_error:
                    safe_addstr(self.stdscr, 1, 2, self.last_error[:200],
                                curses.color_pair(C_ERR) | curses.A_BOLD)
            except Exception as exc:
                safe_addstr(self.stdscr, 2, 2, f"Draw hatası: {exc}",
                            curses.color_pair(C_ERR))
            self.stdscr.refresh()
            key = self._read_key()
            if key is not None:
                self.last_error = None
                try:
                    self.screen.handle_key(key)
                except Exception as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"

    def _read_key(self):
        try:
            key = self.stdscr.getch()
        except curses.error:
            return None

        if key == 27:
            # Possible: ESC alone, Alt+Enter, or Ctrl+Enter (kitty CSI-u)
            self.stdscr.timeout(20)
            try:
                nxt = self.stdscr.getch()
            except curses.error:
                nxt = -1

            if nxt in (10, 13):
                self.stdscr.timeout(60)
                return ALT_ENTER  # Alt+Enter

            if nxt == ord("["):
                seq = bytearray()
                for _ in range(24):
                    try:
                        c = self.stdscr.getch()
                    except curses.error:
                        break
                    if c == -1:
                        break
                    seq.append(c)
                    if 0x40 <= c <= 0x7E:  # CSI final byte
                        break
                self.stdscr.timeout(60)
                # Kitty keyboard protocol: ESC [ code ; modifier u.
                if seq and seq[-1] == ord("u") and b";" in seq:
                    try:
                        body = seq[:-1].decode("ascii", errors="ignore")
                        code_s, mod_s = body.split(";", 1)
                        code = int(code_s)
                        mod = int(mod_s.split(":", 1)[0])
                        if mod & 4:
                            if code in (10, 13):
                                return ALT_ENTER  # Ctrl+Enter (kitty)
                            if 65 <= code <= 90 or 97 <= code <= 122:
                                letter = chr(code).lower()
                                if mod & 1:
                                    return f"CTRL_SHIFT_{letter.upper()}"
                                return CTRL_M if letter == "m" else f"CTRL_{letter.upper()}"
                    except (ValueError, IndexError):
                        pass
                return 27

            self.stdscr.timeout(60)
            return 27

        if key == 10:
            # Ctrl+J (or Ctrl+Enter on terminals that send LF)
            return ALT_ENTER

        return key

    def _drain_events(self) -> None:
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                return
            try:
                self.screen.on_event(event)
            except Exception as exc:
                self.last_error = f"Event hatası: {exc}"


class MenuScreen:
    ITEMS = [
        ("Dashboard",   "Modeller ve ajan atamalarını yönet",        "◉"),
        ("Single Chat", "Tek bir Ollama modeliyle sohbet et",        "◈"),
        ("Multi-Agent", "Aktif ajanlarla sıralı pipeline çalıştır",  "◍"),
        ("Quit",        "Uygulamadan çık",                            "◌"),
    ]

    def __init__(self, app: App):
        self.app = app
        self.idx = 0

    def draw(self) -> None:
        win = self.app.stdscr
        h, w = win.getmaxyx()
        draw_header(win, "◆  O L L A M A   A I   H U B", "v0.5.0")

        top = 3
        for i, (name, desc, icon) in enumerate(self.ITEMS):
            y = top + i * 2
            if y + 1 >= h - 4:
                break
            selected = i == self.idx
            if selected:
                attr = curses.color_pair(C_ACCENT) | curses.A_BOLD
                safe_addstr(win, y, 2, " " * (w - 5),
                            curses.color_pair(C_ACCENT))
                marker = " ▶ "
            else:
                attr = 0
                marker = "   "
            safe_addstr(win, y, 2, marker, attr)
            safe_addstr(win, y, 5, icon, attr)
            safe_addstr(win, y, 8, name, attr)
            safe_addstr(win, y + 1, 10, desc,
                        curses.color_pair(C_DIM) | curses.A_DIM)

        bar_y = h - 4
        try:
            safe_addstr(win, bar_y - 1, 0, "─" * (w - 1),
                        curses.color_pair(C_DIM) | curses.A_DIM)
        except Exception:
            pass
        err = self.app.model_manager.last_error
        if err:
            tag = "● Bağlantı hatası"
            attr = curses.color_pair(C_ERR)
        else:
            tag = f"● Bağlı  ·  {len(self.app.model_manager.names())} model"
            attr = curses.color_pair(C_OK)
        safe_addstr(win, bar_y, 2, tag, attr)

        enabled = self.app.config.enabled_agents()
        labels = {"reviewer": "R", "developer": "D", "tester": "T"}
        chips = "  ".join(f"[{labels[a]}]" if a in enabled else f" {labels[a]} "
                          for a in ("reviewer", "developer", "tester"))
        safe_addstr(win, bar_y, 35, f"Aktif: {chips}",
                    curses.color_pair(C_DIM) | curses.A_DIM)

        draw_footer(win, "↑/↓ seç   Enter aç   r yenile   q çık")

    def handle_key(self, key) -> None:
        if key_in(key, (curses.KEY_UP, "k")):
            self.idx = (self.idx - 1) % len(self.ITEMS)
        elif key_in(key, (curses.KEY_DOWN, "j")):
            self.idx = (self.idx + 1) % len(self.ITEMS)
        elif key_in(key, ENTER_KEYS):
            self._select()
        elif key_eq(key, "q"):
            self.app.quit()
        elif key_eq(key, "r"):
            self.app.model_manager.refresh()

    def _select(self) -> None:
        from ui.dashboard import DashboardScreen
        from ui.chat import ChatScreen
        from ui.multi_agent_view import MultiAgentScreen

        choice = self.ITEMS[self.idx][0]
        if choice == "Dashboard":
            self.app.set_screen(DashboardScreen(self.app))
        elif choice == "Single Chat":
            self.app.set_screen(ChatScreen(self.app))
        elif choice == "Multi-Agent":
            self.app.set_screen(MultiAgentScreen(self.app))
        elif choice == "Quit":
            self.app.quit()

    def on_event(self, event) -> None:
        pass
