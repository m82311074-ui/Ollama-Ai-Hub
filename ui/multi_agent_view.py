"""Multi-agent pipeline screen with thinking display and file writing."""
from __future__ import annotations

import curses
import datetime
import os
import threading
from pathlib import Path

from core.file_writer import (
    FileSpec, extract_files, write_files, guess_output_root,
)
from core.model_manager import ModelManager
from core.multi_agent import MultiAgentRunner
from ui.common import (
    MultiLineEditor, safe_addstr, draw_header, draw_footer, draw_divider,
    wrap_text, key_eq, key_in, ENTER_KEYS, ESCAPE_KEYS, ALT_ENTER,
    ram_status_text, is_ctrl_key,
    C_OK, C_WARN, C_ERR, C_ACCENT, C_DIM, C_USER,
)

STAGE_ORDER = ("reviewer", "developer", "tester")
STAGE_LABEL = {
    "reviewer": "Reviewer (Qwen 2.5 Coder 7B)",
    "developer": "Developer (Qwen3 Coder 30B)",
    "tester": "Tester (Phi-4 Mini)",
}
STAGE_PREFERRED = {
    "reviewer": ("qwen2.5-coder:7b", ("qwen2.5-coder", "7b")),
    "developer": ("qwen3-coder:30b", ("qwen3", "coder", "30b")),
    "tester": ("phi4-mini:latest", ("phi4-mini",)),
}

TABS = (
    ("reviewer",  "1: Reviewer"),
    ("developer", "2: Developer"),
    ("tester",    "3: Tester"),
    ("full",      "4: Tam Rapor"),
)


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _reports_dir() -> Path:
    override = os.environ.get("OLLAMA_HUB_REPORTS_DIR")
    base = Path(override) if override else _project_root() / "reports"
    base.mkdir(parents=True, exist_ok=True)
    return base


class MultiAgentScreen:
    PHASE_INPUT = "input"
    PHASE_RUN   = "run"
    PHASE_DONE  = "done"
    INPUT_HEIGHT = 4
    FOLLOWUP_HEIGHT = 3

    def __init__(self, app):
        self.app = app
        self.phase = self.PHASE_INPUT
        self.editor = MultiLineEditor()
        self.task: str = ""
        self.last_follow_up: str = ""
        self.runner: MultiAgentRunner | None = None
        self.stop_flag = threading.Event()
        self.error: str | None = None

        self.resolved: dict[str, str] = {}
        self.agent_enabled: dict[str, bool] = {}
        self.reviewer_outputs: list[str] = []
        self.reviewer_thinking: list[str] = []
        self.reviewer_ids: list[str] = []
        self.developer_outputs: list[str] = []
        self.developer_thinking: list[str] = []
        self.developer_ids: list[str] = []
        self.tester_outputs: list[str] = []
        self.tester_thinking: list[str] = []
        self.tester_ids: list[str] = []
        self.verdicts: list[tuple[int, str]] = []
        self.status: dict[str, str] = {s: "bekliyor" for s in STAGE_ORDER}

        self.current_stage: str = ""
        self.current_agent_id: str = ""
        self.current_iteration: int = 0
        self.current_buffer: list[str] = []
        self.current_thinking_buf: list[str] = []

        self.active_tab: int = 0
        self.scroll: dict[str, int] = {k: 0 for k, _ in TABS}
        self.saved_path: str = ""
        self.max_iterations: int = 2

        # --- thinking toggle ---
        self.show_thinking: bool = True

        # --- dosya yazımı ---
        self.auto_write: bool = True
        self.manual_output: str = ""
        self.output_path_editor = MultiLineEditor()
        self._editing_output_path = False
        self.write_status: str = ""
        self.write_error: str = ""
        self.written_root: str = ""

    # --- lifecycle ----------------------------------------------------
    def on_enter(self) -> None:
        mgr: ModelManager = self.app.model_manager
        if not mgr.models:
            mgr.refresh()
        pipeline = self.app.config.pipeline()
        active_roles = {item["role"] for item in pipeline
                        if item.get("enabled")}
        for stage in STAGE_ORDER:
            cfg = self.app.config.get(stage)
            self.agent_enabled[stage] = stage in active_roles
            model = cfg.get("model", "")
            if model and mgr.is_available(model):
                self.resolved[stage] = model
            else:
                preferred, kws = STAGE_PREFERRED[stage]
                self.resolved[stage] = mgr.resolve(model or preferred, *kws)

    # --- events -------------------------------------------------------
    def on_event(self, event) -> None:
        kind = event[0]
        if kind == "stage_start":
            name, model, iteration = event[1], event[2], event[3]
            self.current_agent_id = event[4] if len(event) > 4 else name
            self.current_stage = name
            self.current_iteration = iteration
            self.current_buffer = []
            self.current_thinking_buf = []
            self.status[name] = "çalışıyor"
            if name == "reviewer":
                self.active_tab = 0
            elif name == "developer":
                self.active_tab = 1
            elif name == "tester":
                self.active_tab = 2
        elif kind == "thinking_token":
            self.current_thinking_buf.append(event[2])
        elif kind == "token":
            self.current_buffer.append(event[2])
        elif kind == "stage_done":
            name, text, iteration = event[1], event[2], event[3]
            agent_id = event[4] if len(event) > 4 else self.current_agent_id
            thinking = "".join(self.current_thinking_buf)
            if name == "reviewer":
                self.reviewer_outputs.append(text)
                self.reviewer_thinking.append(thinking)
                self.reviewer_ids.append(agent_id)
            elif name == "developer":
                self.developer_outputs.append(text)
                self.developer_thinking.append(thinking)
                self.developer_ids.append(agent_id)
            elif name == "tester":
                self.tester_outputs.append(text)
                self.tester_thinking.append(thinking)
                self.tester_ids.append(agent_id)
            self.status[name] = "tamam"
            self.current_buffer = []
            self.current_thinking_buf = []
            self.current_stage = ""
        elif kind == "verdict":
            self.verdicts.append((event[1], event[2]))
        elif kind == "all_done":
            self.phase = self.PHASE_DONE
            self.current_stage = ""
            self.current_buffer = []
            self.current_thinking_buf = []
            for s in STAGE_ORDER:
                self.status[s] = ("tamam" if self.agent_enabled.get(s)
                                  else "pasif")
            self.active_tab = 3
            self._auto_save_report()
            if self.auto_write:
                self._write_output(force=False)
        elif kind == "cancelled":
            self.phase = self.PHASE_INPUT
            self.current_stage = ""
            self.current_buffer = []
            self.current_thinking_buf = []
        elif kind == "error":
            self.error = event[1]
            self.phase = self.PHASE_INPUT
            self.current_stage = ""
            self.current_buffer = []
            self.current_thinking_buf = []

    # --- output dir ---------------------------------------------------
    def _effective_output_dir(self) -> Path:
        if self.manual_output.strip():
            p = Path(self.manual_output.strip()).expanduser()
            return p if p.is_absolute() else (Path.home() / p)
        return guess_output_root(self.editor.text or self.task)

    # --- file write ---------------------------------------------------
    def _write_output(self, force: bool = False) -> None:
        self.write_status = ""
        self.write_error = ""
        if not self.developer_outputs:
            self.write_error = "Developer çıktısı yok — dosya yazılmadı."
            return
        last_code = self.developer_outputs[-1]
        files = extract_files(last_code)
        format_note = ""
        if not files:
            files = [FileSpec("yanit.md", last_code)]
            format_note = "Dosya biçimi algılanmadı; tam yanıt yanit.md olarak kaydedildi."
        root = self._effective_output_dir()
        result = write_files(files, root, overwrite=force)
        self.written_root = str(root)
        lines = []
        if format_note:
            lines.append(format_note)
        if result.written:
            lines.append(f"✓ {len(result.written)} dosya yazıldı: {root}")
            for rel, size in result.written:
                lines.append(f"   • {rel}  ({size} B)")
        if result.skipped:
            lines.append(f"⚠ {len(result.skipped)} dosya atlandı:")
            for rel, reason in result.skipped:
                lines.append(f"   • {rel} — {reason}")
        if result.errors:
            lines.append(f"✗ {len(result.errors)} hata:")
            for rel, err in result.errors:
                lines.append(f"   • {rel} — {err}")
        self.write_status = "\n".join(lines)
        if result.errors and not result.written:
            self.write_error = self.write_status
            self.write_status = ""
        try:
            log_dir = _reports_dir()
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            (log_dir / f"write_{ts}.log").write_text(
                result.summary(), encoding="utf-8"
            )
        except Exception:
            pass

    # --- report -------------------------------------------------------
    def _build_full_report(self) -> str:
        bar = "═" * 68
        active = [f"{item['role']} ({item['id']})"
                  for item in self.app.config.pipeline()
                  if item.get("enabled")]
        parts = [bar, f"ANA GÖREV:\n{self.task}"]
        if self.last_follow_up:
            parts.append(f"\nEK GÖREV (son):\n{self.last_follow_up}")
        parts.append(f"\nAktif ajanlar: {', '.join(active) or '(hiçbiri)'}")
        parts.append(bar)
        parts.append("")

        # Reviewer
        if not self.agent_enabled.get("reviewer"):
            parts.append("─── REVIEWER (pasif) ───")
            parts.append("")
        elif self.reviewer_outputs:
            for i, rev in enumerate(self.reviewer_outputs, 1):
                header = ("─── REVIEWER (İterasyon {}) ───".format(i)
                          if len(self.reviewer_outputs) > 1
                          else "─── REVIEWER ───")
                if i - 1 < len(self.reviewer_ids) and self.reviewer_ids[i - 1]:
                    header = header[:-4] + f" · {self.reviewer_ids[i - 1]} ───"
                parts.append(header)
                if self.show_thinking and i - 1 < len(self.reviewer_thinking):
                    th = self.reviewer_thinking[i - 1]
                    if th:
                        parts.append(f"💭 Düşünme:\n{th}\n")
                parts.append(rev or "(yok)")
                parts.append("")
        else:
            parts.append("─── REVIEWER ───")
            parts.append("(yok)")
            parts.append("")

        # Developer
        for i, code in enumerate(self.developer_outputs, 1):
            agent_id = self.developer_ids[i - 1] \
                if i - 1 < len(self.developer_ids) else ""
            parts.append(f"─── DEVELOPER (İterasyon {i}) {agent_id} ───")
            if self.show_thinking and i - 1 < len(self.developer_thinking):
                th = self.developer_thinking[i - 1]
                if th:
                    parts.append(f"💭 Düşünme:\n{th}\n")
            parts.append(code or "(yok)")
            parts.append("")

        # Tester
        for i, test in enumerate(self.tester_outputs, 1):
            verdict = ""
            if i - 1 < len(self.verdicts):
                verdict = f"  [VERDICT: {self.verdicts[i-1][1]}]"
            agent_id = self.tester_ids[i - 1] \
                if i - 1 < len(self.tester_ids) else ""
            parts.append(f"─── TESTER (İterasyon {i}) {agent_id}{verdict} ───")
            if self.show_thinking and i - 1 < len(self.tester_thinking):
                th = self.tester_thinking[i - 1]
                if th:
                    parts.append(f"💭 Düşünme:\n{th}\n")
            parts.append(test or "(yok)")
            parts.append("")

        if self.write_status:
            parts.append("─── DOSYA YAZIMI ───")
            parts.append(self.write_status)
        return "\n".join(parts)

    def _auto_save_report(self) -> None:
        try:
            fname = f"report_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            path = _reports_dir() / fname
            path.write_text(self._build_full_report(), encoding="utf-8")
            self.saved_path = str(path)
        except Exception as exc:
            self.saved_path = f"(kayıt hatası: {exc})"

    # --- draw ---------------------------------------------------------
    def draw(self) -> None:
        win = self.app.stdscr
        h, w = win.getmaxyx()

        if self.phase == self.PHASE_INPUT:
            self._draw_input(win, h, w)
            return

        think_tag = "🧠" if self.show_thinking else "·"
        draw_header(win, "◍  Multi-Agent", f"{think_tag}   Esc geri")
        self._draw_tabs(win, 1, w)

        x = 2
        for s in STAGE_ORDER:
            label = STAGE_LABEL[s].split(" (")[0]
            st = self.status[s]
            if not self.agent_enabled.get(s):
                color, icon = C_DIM, "○"
                st = "pasif"
            elif st == "tamam":
                color, icon = C_OK, "✓"
            elif st == "çalışıyor":
                color, icon = C_WARN, "◐"
            else:
                color, icon = C_DIM, "○"
            tag = f" {icon} {label}: {st} "
            safe_addstr(win, 2, x, tag,
                        curses.color_pair(color) | curses.A_BOLD)
            x += len(tag) + 1

        if self.error:
            safe_addstr(win, 3, 2, self.error[: w - 4],
                        curses.color_pair(C_ERR) | curses.A_BOLD)

        body_top = 4
        tab_key = TABS[self.active_tab][0]

        footer_lines = 0
        if self.phase == self.PHASE_DONE:
            if self.saved_path:
                footer_lines += 1
            if self.write_status:
                footer_lines += len(self.write_status.split("\n")) + 1
            elif self.write_error:
                footer_lines += 1
            in_height = self.FOLLOWUP_HEIGHT
            in_top = h - 1 - in_height - footer_lines
            if in_top < body_top + 2:
                in_top = body_top + 2
            body_h = in_top - body_top
        else:
            in_height = 0
            in_top = h
            body_h = h - 2 - body_top

        content = self._tab_content(tab_key)
        lines = wrap_text(content, w - 4)
        total = len(lines)

        scroll = self.scroll.get(tab_key, 0)
        max_scroll = max(0, total - body_h)
        scroll = min(max_scroll, max(0, scroll))
        self.scroll[tab_key] = scroll

        end = total - scroll
        start = max(0, end - body_h)
        for i, line in enumerate(lines[start:end]):
            safe_addstr(win, body_top + i, 2, line)

        if self.phase == self.PHASE_DONE:
            row = in_top
            if self.saved_path:
                safe_addstr(win, row, 2,
                            f"📄 {self.saved_path}"[: w - 4],
                            curses.color_pair(C_DIM) | curses.A_DIM)
                row += 1
            if self.write_status:
                for line in self.write_status.split("\n"):
                    safe_addstr(win, row, 2, line[: w - 4],
                                curses.color_pair(C_OK))
                    row += 1
            elif self.write_error:
                safe_addstr(win, row, 2, self.write_error[: w - 4],
                            curses.color_pair(C_ERR) | curses.A_BOLD)
                row += 1

            draw_divider(win, in_top - 1 if in_top > body_top + 1 else in_top,
                         w, "─", curses.color_pair(C_DIM) | curses.A_DIM)
            label = "Ek görev: "
            safe_addstr(win, in_top, 2, label,
                        curses.color_pair(C_USER) | curses.A_BOLD)
            self.editor.draw(win, in_top, 2 + len(label),
                             w - 4 - len(label), height=in_height, active=True)
            auto = "auto:ON" if self.auto_write else "auto:OFF"
            think_state = "🧠" if self.show_thinking else "·"
            draw_footer(win,
                        f"iter={self.max_iterations}   {auto}   {think_state}   "
                        "Enter ek görev   Ctrl+T düşünme   Ctrl+W yaz   Ctrl+O hedef   "
                        "Ctrl+Shift+A auto   Ctrl+G kaydet   Esc geri",
                        right_text=ram_status_text(w))
        else:
            think_state = "🧠" if self.show_thinking else "·"
            draw_footer(win,
                        f"Yanıt akıyor...   {think_state}   "
                        "1/2/3/4 sekme   Ctrl+T düşünme   Esc iptal",
                        right_text=ram_status_text(w))

    def _draw_tabs(self, win, y: int, w: int) -> None:
        x = 2
        for i, (_, label) in enumerate(TABS):
            active = i == self.active_tab
            if active:
                attr = curses.color_pair(C_ACCENT) | curses.A_BOLD
                tag = f" ▸{label} "
            else:
                attr = curses.color_pair(C_DIM)
                tag = f"  {label} "
            safe_addstr(win, y, x, tag, attr)
            x += len(tag) + 1

    def _draw_input(self, win, h: int, w: int) -> None:
        draw_header(win, "◍  Multi-Agent — Görev Tanımı", "Esc geri")
        if self.error:
            safe_addstr(win, 1, 2, self.error[: w - 4],
                        curses.color_pair(C_ERR) | curses.A_BOLD)

        if self._editing_output_path:
            safe_addstr(win, 2, 2, "Çıktı klasörü (boş: otomatik):",
                        curses.color_pair(C_OK) | curses.A_BOLD)
            self.output_path_editor.draw(win, 3, 2, w - 4,
                                          height=1, active=True)
            draw_footer(win,
                        "Enter onayla   Esc iptal   "
                        "(örn: ~/Masaüstü/benim-proje)",
                        right_text=ram_status_text(w))
            return

        safe_addstr(win, 2, 2, "Görev (birden çok satır olabilir):",
                    curses.color_pair(C_OK) | curses.A_BOLD)
        in_height = self.INPUT_HEIGHT
        self.editor.draw(win, 3, 2, w - 4, height=in_height, active=True)
        y = 3 + in_height + 1

        safe_addstr(win, y, 2, "Çalışma sırası (Dashboard'dan değiştirilir):",
                    curses.A_BOLD)
        active_pipeline = [item for item in self.app.config.pipeline()
                           if item.get("enabled")]
        max_show = min(4, len(active_pipeline), max(1, h - y - 12))
        for i, item in enumerate(active_pipeline[:max_show]):
            stage = item["role"]
            model = item.get("model") or "?"
            available = self.app.model_manager.is_available(model)
            icon = "✓" if available else "⚠"
            color = C_OK if available else C_WARN
            safe_addstr(win, y + 1 + i, 4,
                        f"{i + 1}. [{icon}] {STAGE_LABEL[stage]} "
                        f"({item['id']}): {model}",
                        curses.color_pair(color))
        if len(active_pipeline) > max_show:
            safe_addstr(win, y + 1 + max_show, 4,
                        f"… ve {len(active_pipeline) - max_show} ajan daha",
                        curses.color_pair(C_DIM))

        info_y = y + 2 + max_show + (1 if len(active_pipeline) > max_show else 0)
        out_dir = self._effective_output_dir()
        out_str = str(out_dir)
        if len(out_str) > w - 24:
            out_str = "…" + out_str[-(w - 26):]
        tag = "(manuel)" if self.manual_output.strip() else "(otomatik)"
        safe_addstr(win, info_y, 2,
                    f"Çıktı klasörü: {out_str}  {tag}   (Ctrl+O: değiştir)",
                    curses.color_pair(C_DIM))

        auto = "AÇIK" if self.auto_write else "KAPALI"
        think_state = "AÇIK" if self.show_thinking else "KAPALI"
        safe_addstr(win, info_y + 1, 2,
                    f"Otomatik yazma: {auto}   Düşünme: {think_state}   "
                    "(Ctrl+A / Ctrl+T: toggle)",
                    curses.color_pair(C_DIM))

        has_reviewer = any(item["role"] == "reviewer"
                           for item in active_pipeline)
        iter_label = self.max_iterations if has_reviewer \
                     else 1
        safe_addstr(win, info_y + 2, 2,
                    f"İterasyon: {iter_label}  (+/-)   "
                    "(Reviewer her iterasyonda çalışır)",
                    curses.color_pair(C_DIM))

        enabled_count = len(active_pipeline)
        draw_footer(win,
                    f"{enabled_count} ajan aktif   Enter başlat   "
                    "Ctrl+A/C/V seç-kopyala-yapıştır   Ctrl+T düşünme   "
                    "Ctrl+O çıktı   Ctrl+Shift+A auto   +/- iter   Esc geri",
                    right_text=ram_status_text(w))

    def _tab_content(self, tab_key: str) -> str:
        if tab_key == "reviewer":
            if not self.agent_enabled.get("reviewer") \
               and not self.reviewer_outputs:
                return "(Reviewer pasif — Dashboard'dan açabilirsiniz)"
            return self._stage_content_with_thinking(
                self.reviewer_outputs,
                self.reviewer_thinking,
                self.reviewer_ids,
                self.current_stage == "reviewer",
            )
        if tab_key == "developer":
            if not self.agent_enabled.get("developer") \
               and not self.developer_outputs:
                return "(Developer pasif — Dashboard'dan açabilirsiniz)"
            return self._stage_content_with_thinking(
                self.developer_outputs,
                self.developer_thinking,
                self.developer_ids,
                self.current_stage == "developer",
            )
        if tab_key == "tester":
            if not self.agent_enabled.get("tester") and not self.tester_outputs:
                return "(Tester pasif — Dashboard'dan açabilirsiniz)"
            parts = []
            for i, test in enumerate(self.tester_outputs, 1):
                verdict = ""
                if i - 1 < len(self.verdicts):
                    verdict = f"  → {self.verdicts[i-1][1]}"
                if self.show_thinking and i - 1 < len(self.tester_thinking):
                    th = self.tester_thinking[i - 1]
                    if th:
                        parts.append(f"💭 Düşünme (İterasyon {i}):\n{th}\n")
                agent_id = self.tester_ids[i - 1] \
                    if i - 1 < len(self.tester_ids) else ""
                if len(self.tester_outputs) > 1 or agent_id:
                    parts.append(f"─── İterasyon {i} · {agent_id}{verdict} ───")
                parts.append(test)
            if self.current_stage == "tester":
                if self.show_thinking and self.current_thinking_buf:
                    parts.append(
                        f"💭 Düşünme (akan):\n{''.join(self.current_thinking_buf)}\n"
                    )
                parts.append(
                    f"─── {self.current_agent_id} · "
                    f"İterasyon {self.current_iteration} (akan) ───"
                )
                parts.append("".join(self.current_buffer))
            return "\n\n".join(parts) if parts else "(henüz çıktı yok)"
        if tab_key == "full":
            return self._build_full_report()
        return ""

    def _stage_content_with_thinking(self, outputs: list[str],
                                     thinking_list: list[str],
                                     agent_ids: list[str],
                                     streaming: bool) -> str:
        parts = []
        for i, code in enumerate(outputs, 1):
            if self.show_thinking and i - 1 < len(thinking_list):
                th = thinking_list[i - 1]
                if th:
                    parts.append(f"💭 Düşünme (İterasyon {i}):\n{th}\n")
            agent_id = agent_ids[i - 1] if i - 1 < len(agent_ids) else ""
            if len(outputs) > 1 or agent_id:
                parts.append(f"─── İterasyon {i} · {agent_id} ───")
            parts.append(code)
        if streaming:
            if self.show_thinking and self.current_thinking_buf:
                parts.append(
                    f"💭 Düşünme (akan):\n{''.join(self.current_thinking_buf)}\n"
                )
            parts.append(
                f"─── {self.current_agent_id} · "
                f"İterasyon {self.current_iteration} (akan) ───"
            )
            parts.append("".join(self.current_buffer))
        return "\n\n".join(parts) if parts else "(henüz çıktı yok)"

    # --- keys ---------------------------------------------------------
    def handle_key(self, key) -> None:
        from ui.main_window import MenuScreen

        if self.phase == self.PHASE_INPUT:
            if self._editing_output_path:
                self._handle_output_path_key(key)
                return
            if key == ALT_ENTER:
                self.editor.insert_newline()
                return
            if key_in(key, ESCAPE_KEYS):
                if not self.editor.is_empty():
                    self.editor.clear()
                else:
                    self.app.set_screen(MenuScreen(self.app))
            elif key_in(key, ENTER_KEYS):
                self._start()
            elif is_ctrl_key(key, "o"):
                self._open_output_path_editor()
            elif is_ctrl_key(key, "a", shift=True):
                self.auto_write = not self.auto_write
            elif is_ctrl_key(key, "t"):
                self.show_thinking = not self.show_thinking
            elif key_eq(key, "+") or key_eq(key, "="):
                self.max_iterations = min(5, self.max_iterations + 1)
            elif key_eq(key, "-"):
                self.max_iterations = max(1, self.max_iterations - 1)
            else:
                self.editor.handle(key)
            return

        tab_key = TABS[self.active_tab][0]
        if key == ALT_ENTER and self.phase == self.PHASE_DONE:
            self.editor.insert_newline()
            return
        if key_in(key, ESCAPE_KEYS):
            if self.phase == self.PHASE_RUN:
                self.stop_flag.set()
                self.app.set_screen(MenuScreen(self.app))
            elif not self.editor.is_empty():
                self.editor.clear()
            else:
                self.app.set_screen(MenuScreen(self.app))
            return

        if key_eq(key, curses.KEY_PPAGE):
            self.scroll[tab_key] = self.scroll.get(tab_key, 0) + 5
        elif key_eq(key, curses.KEY_NPAGE):
            self.scroll[tab_key] = max(0, self.scroll.get(tab_key, 0) - 5)
        elif self.phase == self.PHASE_DONE:
            if key_in(key, ENTER_KEYS):
                self._submit_follow_up()
            elif is_ctrl_key(key, "w") and self.editor.is_empty():
                self._write_output(force=False)
            elif is_ctrl_key(key, "w", shift=True) and self.editor.is_empty():
                self._write_output(force=True)
            elif is_ctrl_key(key, "o") and self.editor.is_empty():
                self._open_output_path_editor()
            elif is_ctrl_key(key, "a", shift=True) and self.editor.is_empty():
                self.auto_write = not self.auto_write
            elif is_ctrl_key(key, "t") and self.editor.is_empty():
                self.show_thinking = not self.show_thinking
            elif key_eq(key, "+") or key_eq(key, "="):
                self.max_iterations = min(5, self.max_iterations + 1)
            elif key_eq(key, "-"):
                self.max_iterations = max(1, self.max_iterations - 1)
            elif is_ctrl_key(key, "g") and self.editor.is_empty():
                self._auto_save_report()
            elif key_in(key, ("1", "2", "3", "4")) and self.editor.is_empty():
                ch = key if isinstance(key, str) else chr(key)
                self.active_tab = int(ch) - 1
            else:
                self.editor.handle(key)
        elif self.phase == self.PHASE_RUN:
            if key_in(key, ("1", "2", "3", "4")):
                ch = key if isinstance(key, str) else chr(key)
                self.active_tab = int(ch) - 1
            elif is_ctrl_key(key, "t"):
                self.show_thinking = not self.show_thinking

    def _open_output_path_editor(self) -> None:
        current = self.manual_output.strip() or str(self._effective_output_dir())
        self.output_path_editor.lines = [current]
        self.output_path_editor.cursor_line = 0
        self.output_path_editor.cursor_col = len(current)
        self._editing_output_path = True

    def _handle_output_path_key(self, key) -> None:
        if key_in(key, ESCAPE_KEYS):
            self._editing_output_path = False
            return
        if key_in(key, ENTER_KEYS):
            text = self.output_path_editor.text.strip()
            self.manual_output = text
            self._editing_output_path = False
            return
        self.output_path_editor.handle(key)

    # --- logic --------------------------------------------------------
    def _start(self) -> None:
        task = self.editor.text.strip()
        if not task:
            return
        self.on_enter()
        pipeline = [item for item in self.app.config.pipeline()
                    if item.get("enabled")]
        enabled = list(dict.fromkeys(item["role"] for item in pipeline))
        if not pipeline:
            self.error = ("Hiç ajan aktif değil. Dashboard → 2: Ajanlar "
                          "sekmesinden en az birini açın.")
            return

        self.task = task
        self.last_follow_up = ""
        self.editor.clear()
        self._reset_run_state()
        self.phase = self.PHASE_RUN
        self.error = None
        self.saved_path = ""
        self.write_status = ""
        self.write_error = ""
        self.written_root = ""
        self.stop_flag.clear()

        self.runner = MultiAgentRunner(
            self.app.client,
            self.resolved["reviewer"],
            self.resolved["developer"],
            self.resolved["tester"],
            max_iterations=self.max_iterations,
            enabled_agents=enabled,
            enable_thinking=self.show_thinking,
            pipeline=pipeline,
        )
        self.runner.start(task, self.app.events, self.stop_flag)

    def _submit_follow_up(self) -> None:
        text = self.editor.text.strip()
        if not text or not self.runner:
            return
        self.editor.clear()
        self.runner.max_iterations = self.max_iterations
        self.runner.enable_thinking = self.show_thinking

        previous_code = self.developer_outputs[-1] if self.developer_outputs else ""
        previous_review = (self.reviewer_outputs[-1]
                           if self.reviewer_outputs else "")
        context = {
            "reviewer": previous_review,
            "last_code": previous_code,
            "follow_up": text,
        }
        self.last_follow_up = text

        self.reviewer_outputs = []
        self.reviewer_thinking = []
        self.reviewer_ids = []
        self.developer_outputs = []
        self.developer_thinking = []
        self.developer_ids = []
        self.tester_outputs = []
        self.tester_thinking = []
        self.tester_ids = []
        self.verdicts = []
        self.status = {s: ("pasif" if not self.agent_enabled.get(s)
                           else "bekliyor") for s in STAGE_ORDER}
        self.current_stage = ""
        self.current_agent_id = ""
        self.current_iteration = 0
        self.current_buffer = []
        self.current_thinking_buf = []
        self.active_tab = 1
        self.saved_path = ""
        self.write_status = ""
        self.write_error = ""
        self.written_root = ""
        self.phase = self.PHASE_RUN
        self.error = None
        self.stop_flag.clear()

        self.runner.start(self.task, self.app.events, self.stop_flag,
                          follow_up_context=context)

    def _reset_run_state(self) -> None:
        self.reviewer_outputs = []
        self.reviewer_thinking = []
        self.reviewer_ids = []
        self.developer_outputs = []
        self.developer_thinking = []
        self.developer_ids = []
        self.tester_outputs = []
        self.tester_thinking = []
        self.tester_ids = []
        self.verdicts = []
        self.status = {s: ("pasif" if not self.agent_enabled.get(s)
                           else "bekliyor") for s in STAGE_ORDER}
        self.current_stage = ""
        self.current_agent_id = ""
        self.current_iteration = 0
        self.current_buffer = []
        self.current_thinking_buf = []
        self.active_tab = 0
        self.scroll = {k: 0 for k, _ in TABS}
