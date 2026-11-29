"""Shared curses helpers: colors, box drawing, key matching, line editor,
system status (CPU / RAM / GPU)."""
from __future__ import annotations

import curses

# --- color pairs ---------------------------------------------------------
C_HEADER = 1
C_OK = 2
C_WARN = 3
C_ERR = 4
C_ACCENT = 5
C_DIM = 6
C_USER = 7
C_AGENT = 8
C_LINK = 9

# --- box drawing ---------------------------------------------------------
BOX_H = "─"
BOX_V = "│"
BOX_TL = "╭"
BOX_TR = "╮"
BOX_BL = "╰"
BOX_BR = "╯"
BOX_LT = "├"
BOX_RT = "┤"
BOX_TT = "┬"
BOX_BT = "┴"
BOX_X = "┼"
DBOX_H = "═"
DBOX_V = "║"

# --- key sentinels -------------------------------------------------------
ALT_ENTER = "ALT_ENTER"

ESCAPE_KEYS    = (27, "\x1b")
ENTER_KEYS     = (13, curses.KEY_ENTER, "\r")
BACKSPACE_KEYS = (curses.KEY_BACKSPACE, 8, 127, "\x08", "\x7f", "\b")


def key_eq(key, code) -> bool:
    if isinstance(key, str) and isinstance(code, str):
        return key == code
    if isinstance(key, int) and isinstance(code, int):
        return key == code
    if isinstance(key, int) and isinstance(code, str) and len(code) == 1:
        return key == ord(code)
    if isinstance(key, str) and isinstance(code, int) and len(key) == 1:
        return ord(key) == code
    return False


def key_in(key, codes) -> bool:
    return any(key_eq(key, c) for c in codes)


def is_printable(key) -> bool:
    return (isinstance(key, str) and len(key) >= 1
            and key != ALT_ENTER and key.isprintable())


# --- init ----------------------------------------------------------------
def init_colors() -> None:
    try:
        if not curses.has_colors():
            return
        curses.start_color()
        try:
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK
        curses.init_pair(C_HEADER, curses.COLOR_CYAN, bg)
        curses.init_pair(C_OK, curses.COLOR_GREEN, bg)
        curses.init_pair(C_WARN, curses.COLOR_YELLOW, bg)
        curses.init_pair(C_ERR, curses.COLOR_RED, bg)
        curses.init_pair(C_ACCENT, curses.COLOR_MAGENTA, bg)
        curses.init_pair(C_DIM, curses.COLOR_WHITE, bg)
        curses.init_pair(C_USER, curses.COLOR_BLUE, bg)
        curses.init_pair(C_AGENT, curses.COLOR_GREEN, bg)
        curses.init_pair(C_LINK, curses.COLOR_CYAN, bg)
    except curses.error:
        pass


# --- safe draw -----------------------------------------------------------
def safe_addstr(win, y: int, x: int, text: str, attr: int = 0,
                max_len: int | None = None) -> None:
    try:
        h, w = win.getmaxyx()
        if y < 0 or y >= h or x < 0 or x >= w or not text:
            return
        if max_len is None:
            max_len = w - x
        if max_len <= 0:
            return
        win.addnstr(y, x, text, max_len, attr)
    except curses.error:
        pass


def draw_header(win, title: str, subtitle: str = "",
                subtitle_attr: int = 0) -> None:
    h, w = win.getmaxyx()
    attr = curses.color_pair(C_HEADER) | curses.A_BOLD
    safe_addstr(win, 0, 0, " " * max(0, w - 1), attr)
    safe_addstr(win, 0, 2, title, attr)
    if subtitle:
        sx = w - len(subtitle) - 2
        if sx > len(title) + 4:
            safe_addstr(win, 0, sx, subtitle, subtitle_attr or attr)


def draw_footer(win, text: str, right_text: str = "") -> None:
    h, w = win.getmaxyx()
    attr = curses.color_pair(C_DIM) | curses.A_DIM
    safe_addstr(win, h - 1, 0, " " * max(0, w - 1), attr)
    safe_addstr(win, h - 1, 2, text, attr)
    if right_text and len(right_text) + 4 < w:
        rx = w - len(right_text) - 2
        if rx > 2 + len(text) + 2:
            safe_addstr(win, h - 1, rx, right_text, attr)


def draw_divider(win, y: int, w: int, char: str = BOX_H, attr: int = 0) -> None:
    safe_addstr(win, y, 0, char * max(0, w - 1), attr)


def wrap_text(text: str, width: int) -> list[str]:
    if width <= 0:
        return [""]
    out: list[str] = []
    for paragraph in text.split("\n"):
        if paragraph == "":
            out.append("")
            continue
        current = ""
        for word in paragraph.split(" "):
            if len(word) > width:
                if current:
                    out.append(current)
                    current = ""
                while len(word) > width:
                    out.append(word[:width])
                    word = word[width:]
                current = word
            elif not current:
                current = word
            elif len(current) + 1 + len(word) <= width:
                current += " " + word
            else:
                out.append(current)
                current = word
        if current:
            out.append(current)
    return out or [""]


# --- MultiLineEditor -----------------------------------------------------
class MultiLineEditor:
    def __init__(self, initial: str = ""):
        self.lines: list[str] = initial.split("\n") if initial else [""]
        self.cursor_line = 0
        self.cursor_col = len(self.lines[0]) if initial else 0
        self.scroll_line = 0
        self._pending: list[int] = []

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def is_empty(self) -> bool:
        return len(self.lines) == 1 and self.lines[0] == ""

    def clear(self) -> None:
        self.lines = [""]
        self.cursor_line = 0
        self.cursor_col = 0
        self.scroll_line = 0
        self._pending = []

    def insert_newline(self) -> None:
        cur = self.lines[self.cursor_line]
        before, after = cur[:self.cursor_col], cur[self.cursor_col:]
        self.lines[self.cursor_line] = before
        self.lines.insert(self.cursor_line + 1, after)
        self.cursor_line += 1
        self.cursor_col = 0

    def _insert(self, s: str) -> None:
        line = self.lines[self.cursor_line]
        self.lines[self.cursor_line] = (
            line[:self.cursor_col] + s + line[self.cursor_col:]
        )
        self.cursor_col += len(s)

    def _try_decode_pending(self) -> str | None:
        try:
            data = bytes(self._pending)
            text = data.decode("utf-8")
            self._pending = []
            return text
        except UnicodeDecodeError as exc:
            if "unexpected end" in exc.reason:
                return None
            self._pending = []
            return None

    def handle(self, key) -> None:
        if key == ALT_ENTER:
            self.insert_newline()
            return
        if key_in(key, BACKSPACE_KEYS):
            if self._pending:
                self._pending = []
                return
            if self.cursor_col > 0:
                line = self.lines[self.cursor_line]
                self.lines[self.cursor_line] = (
                    line[:self.cursor_col - 1] + line[self.cursor_col:]
                )
                self.cursor_col -= 1
            elif self.cursor_line > 0:
                prev_len = len(self.lines[self.cursor_line - 1])
                self.lines[self.cursor_line - 1] += self.lines[self.cursor_line]
                del self.lines[self.cursor_line]
                self.cursor_line -= 1
                self.cursor_col = prev_len
        elif key_eq(key, curses.KEY_DC):
            line = self.lines[self.cursor_line]
            if self.cursor_col < len(line):
                self.lines[self.cursor_line] = (
                    line[:self.cursor_col] + line[self.cursor_col + 1:]
                )
            elif self.cursor_line < len(self.lines) - 1:
                self.lines[self.cursor_line] += self.lines[self.cursor_line + 1]
                del self.lines[self.cursor_line + 1]
        elif key_eq(key, curses.KEY_LEFT):
            if self.cursor_col > 0:
                self.cursor_col -= 1
            elif self.cursor_line > 0:
                self.cursor_line -= 1
                self.cursor_col = len(self.lines[self.cursor_line])
        elif key_eq(key, curses.KEY_RIGHT):
            if self.cursor_col < len(self.lines[self.cursor_line]):
                self.cursor_col += 1
            elif self.cursor_line < len(self.lines) - 1:
                self.cursor_line += 1
                self.cursor_col = 0
        elif key_eq(key, curses.KEY_UP):
            if self.cursor_line > 0:
                self.cursor_line -= 1
                self.cursor_col = min(self.cursor_col,
                                      len(self.lines[self.cursor_line]))
        elif key_eq(key, curses.KEY_DOWN):
            if self.cursor_line < len(self.lines) - 1:
                self.cursor_line += 1
                self.cursor_col = min(self.cursor_col,
                                      len(self.lines[self.cursor_line]))
        elif key_eq(key, curses.KEY_HOME):
            self.cursor_col = 0
        elif key_eq(key, curses.KEY_END):
            self.cursor_col = len(self.lines[self.cursor_line])
        elif isinstance(key, str):
            if key.isprintable():
                self._insert(key)
        elif isinstance(key, int):
            if 32 <= key < 127:
                self._insert(chr(key))
            elif 128 <= key < 256:
                self._pending.append(key)
                decoded = self._try_decode_pending()
                if decoded:
                    self._insert(decoded)

    def draw(self, win, y: int, x: int, width: int, height: int = 1,
             active: bool = True) -> None:
        if width < 4 or height < 1:
            return
        if self.cursor_line < self.scroll_line:
            self.scroll_line = self.cursor_line
        if self.cursor_line >= self.scroll_line + height:
            self.scroll_line = self.cursor_line - height + 1
        if self.scroll_line < 0:
            self.scroll_line = 0

        for i in range(height):
            line_idx = self.scroll_line + i
            if line_idx >= len(self.lines):
                break
            line = self.lines[line_idx]
            if len(line) + 1 > width - 2 and line_idx == self.cursor_line:
                start = max(0, self.cursor_col - (width - 3))
            else:
                start = 0
            visible = line[start:start + width - 2]
            attr = curses.A_BOLD if active else 0
            safe_addstr(win, y + i, x, visible, attr)
            if active and line_idx == self.cursor_line:
                cx = x + (self.cursor_col - start)
                if x <= cx < x + width - 1:
                    ch = line[self.cursor_col] if self.cursor_col < len(line) else " "
                    try:
                        win.addnstr(y + i, cx, ch, 1, curses.A_REVERSE)
                    except curses.error:
                        pass

    def line_count(self) -> int:
        return len(self.lines)


LineEditor = MultiLineEditor


# =========================================================================
# System status (CPU / RAM / GPU)
# =========================================================================

# --- RAM -----------------------------------------------------------------
_RAM_CACHE: dict = {"at": 0.0, "value": None}


def _ram_via_proc() -> tuple[int, int] | None:
    try:
        total = 0
        available = 0
        with open("/proc/meminfo", "r", encoding="ascii",
                  errors="replace") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1]) * 1024
                elif line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) * 1024
                if total and available:
                    break
        if total > 0:
            if available <= 0:
                available = total
            return (total - available, total)
    except Exception:
        pass
    return None


def _ram_via_sysconf() -> tuple[int, int] | None:
    try:
        import os
        page = os.sysconf("SC_PAGE_SIZE")
        total = page * os.sysconf("SC_PHYS_PAGES")
        avail = page * os.sysconf("SC_AVPHYS_PAGES")
        if total > 0:
            return (total - avail, total)
    except Exception:
        pass
    return None


def _ram_usage() -> tuple[int, int] | None:
    import time
    now = time.time()
    if now - _RAM_CACHE["at"] < 1.0:
        return _RAM_CACHE["value"]
    _RAM_CACHE["value"] = _ram_via_proc() or _ram_via_sysconf()
    _RAM_CACHE["at"] = now
    return _RAM_CACHE["value"]


# --- CPU -----------------------------------------------------------------
_CPU_CACHE: dict = {
    "at": 0.0, "usage": None,
    "prev_idle": 0, "prev_total": 0,
}


def _cpu_usage() -> int | None:
    import time
    now = time.time()
    if now - _CPU_CACHE["at"] < 1.0 and _CPU_CACHE["usage"] is not None:
        return _CPU_CACHE["usage"]
    try:
        with open("/proc/stat", "r", encoding="ascii",
                  errors="replace") as f:
            line = f.readline()
        parts = line.split()
        if not parts or parts[0] != "cpu":
            return None
        nums = [int(x) for x in parts[1:]]
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        total = sum(nums[:8])
        prev_idle = _CPU_CACHE["prev_idle"]
        prev_total = _CPU_CACHE["prev_total"]
        _CPU_CACHE["prev_idle"] = idle
        _CPU_CACHE["prev_total"] = total
        if prev_total == 0:
            # İlk çağrı: loadavg ile hızlı tahmin
            try:
                import os
                load = os.getloadavg()[0]
                cores = os.cpu_count() or 1
                usage = min(100, max(0, int(100 * load / cores)))
            except Exception:
                usage = 0
        else:
            d_idle = idle - prev_idle
            d_total = total - prev_total
            if d_total <= 0:
                usage = 0
            else:
                usage = int(100 * (1 - d_idle / d_total))
                usage = min(100, max(0, usage))
        _CPU_CACHE["usage"] = usage
        _CPU_CACHE["at"] = now
        return usage
    except Exception:
        return None


# --- GPU (nvidia-smi via background thread) ------------------------------
_GPU_STATE: dict = {
    "util": None, "used_mb": None, "total_mb": None,
    "at": 0.0, "err": None,
}
_GPU_THREAD = None
_GPU_THREAD_LOCK = None


def _gpu_poll_loop() -> None:
    import subprocess
    import time
    while True:
        try:
            r = subprocess.run(
                ["nvidia-smi",
                 "--query-gpu=utilization.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2.0,
            )
            if r.returncode != 0 or not r.stdout.strip():
                _GPU_STATE["err"] = "nvidia-smi rc!=0"
            else:
                line = r.stdout.strip().split("\n")[0]
                parts = [p.strip() for p in line.split(",")]

                def _to_int(s):
                    try:
                        return int(float(s))
                    except (ValueError, TypeError):
                        return None

                util = _to_int(parts[0]) if len(parts) > 0 else None
                used = _to_int(parts[1]) if len(parts) > 1 else None
                total = _to_int(parts[2]) if len(parts) > 2 else None
                if util is not None and used is not None and total and total > 0:
                    _GPU_STATE["util"] = util
                    _GPU_STATE["used_mb"] = used
                    _GPU_STATE["total_mb"] = total
                    _GPU_STATE["err"] = None
                else:
                    _GPU_STATE["err"] = "parse"
        except FileNotFoundError:
            _GPU_STATE["err"] = "nvidia-smi yok"
            _GPU_STATE["at"] = time.time()
            return        # GPU yok — thread'i bitir
        except subprocess.TimeoutExpired:
            _GPU_STATE["err"] = "timeout"
        except Exception as exc:
            _GPU_STATE["err"] = str(exc)
        _GPU_STATE["at"] = time.time()
        time.sleep(1.0)


def _ensure_gpu_poll() -> None:
    global _GPU_THREAD, _GPU_THREAD_LOCK
    if _GPU_THREAD is not None:
        return
    import threading
    if _GPU_THREAD_LOCK is None:
        _GPU_THREAD_LOCK = threading.Lock()
    with _GPU_THREAD_LOCK:
        if _GPU_THREAD is None:
            _GPU_THREAD = threading.Thread(
                target=_gpu_poll_loop, daemon=True, name="gpu-poll"
            )
            _GPU_THREAD.start()


def _gpu_usage() -> tuple[int, int, int] | None:
    _ensure_gpu_poll()
    if _GPU_STATE["util"] is None:
        return None
    return (_GPU_STATE["util"],
            _GPU_STATE["used_mb"],
            _GPU_STATE["total_mb"])


# --- combine -------------------------------------------------------------
def system_status_text(width: int = 200) -> str:
    """Alt barda gösterilecek CPU/RAM/GPU metni.

    Terminal genişliğine göre 3 kademe:
      >= 120: detaylı (GB / MB değerleriyle)
      >=  85: yüzde özeti
      <   85: çok kısa (CPU + RAM)
    """
    cpu = _cpu_usage()
    ram = _ram_usage()
    gpu = _gpu_usage()

    short: list[str] = []
    full: list[str] = []
    tiny: list[str] = []

    if cpu is not None:
        short.append(f"CPU {cpu}%")
        full.append(f"CPU {cpu}%")
        tiny.append(f"CPU {cpu}%")

    if ram is not None:
        u, t = ram
        pct = int(100 * u / t) if t else 0
        short.append(f"RAM {pct}%")
        full.append(f"RAM {u / (1024**3):.1f}/{t / (1024**3):.1f}GB ({pct}%)")
        tiny.append(f"RAM {pct}%")

    if gpu is not None:
        util, used, total = gpu
        short.append(f"GPU {util}%")
        full.append(f"GPU {util}%")
        if total:
            vram_pct = int(100 * used / total)
            short.append(f"VRAM {vram_pct}%")
            full.append(f"VRAM {used}/{total}MB ({vram_pct}%)")
            tiny.append(f"GPU {util}%")

    sep = " · "
    if width >= 120:
        return sep.join(full) if full else "?"
    if width >= 85:
        return sep.join(short) if short else "?"
    return sep.join(tiny) if tiny else "?"


# --- backward-compat -----------------------------------------------------
def ram_status_text(width: int = 200) -> str:
    """Eski isim — yeni system_status_text'e delege eder."""
    return system_status_text(width)