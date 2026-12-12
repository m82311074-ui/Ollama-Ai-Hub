"""Single-model chat: multi-line input, /k code loading, thinking display."""
from __future__ import annotations

import curses
import threading
from pathlib import Path

from ui.common import (
    MultiLineEditor, safe_addstr, draw_header, draw_footer, draw_divider,
    wrap_text, key_eq, key_in, ENTER_KEYS, ESCAPE_KEYS, ALT_ENTER,
    ram_status_text, is_ctrl_key,
    C_USER, C_AGENT, C_ERR, C_OK, C_ACCENT, C_DIM, C_LINK, C_WARN,
)


HELP_TEXT = """Komutlar (başında /):
  /m <model>          model seç (arg yoksa picker aç)
  /k <dosya_yolu>     dosyayı yükle (kod analizi için)
  /klist              yüklü dosyaları listele
  /kclear             yüklü dosyaları temizle
  /c                  sohbeti temizle
  Ctrl+T              düşünme görünümünü aç/kapa
  /q                  ana menüye dön
  /h                  bu yardımı göster

Klavye:
  Enter               gönder
  Ctrl+Enter / Alt+Enter / Ctrl+J   yeni satır
  PgUp/PgDn           kaydır"""


class ChatScreen:
    PHASE_PICK = "pick"
    PHASE_CHAT = "chat"
    PHASE_STREAM = "stream"
    IN_HEIGHT = 3

    def __init__(self, app):
        self.app = app
        self.models = self.app.model_manager.names()
        self.pick_idx = 0
        self.phase = self.PHASE_PICK if self.models else self.PHASE_CHAT
        self.model: str | None = None
        self.messages: list[dict] = []
        self.editor = MultiLineEditor()
        self.loaded_files: list[dict] = []
        self.streaming_buf: list[str] = []
        self.thinking_buf: list[str] = []
        self.show_thinking: bool = True
        self.scroll = 0
        self.stop_flag = threading.Event()
        self.chat_id: int | None = None
        self.error: str | None = None
        self._prompting_path = False

    def on_enter(self) -> None:
        if self.models and self.phase == self.PHASE_PICK:
            self.pick_idx = 0

    # --- events -------------------------------------------------------
    def on_event(self, event) -> None:
        kind = event[0]
        if kind == "chat_thinking":
            self.thinking_buf.append(event[1])
        elif kind == "chat_token":
            self.streaming_buf.append(event[1])
        elif kind == "chat_done":
            content = event[1]
            thinking = event[2] if len(event) > 2 else ""
            self.streaming_buf = []
            self.thinking_buf = []
            self.messages.append({
                "role": "assistant",
                "content": content,
                "thinking": thinking,
            })
            if self.chat_id is not None:
                try:
                    self.app.history.add_message(self.chat_id, "assistant", content)
                except Exception:
                    pass
            self.phase = self.PHASE_CHAT
            self.scroll = 0
        elif kind == "chat_error":
            self.error = event[1]
            self.streaming_buf = []
            self.thinking_buf = []
            self.phase = self.PHASE_CHAT

    # --- draw ---------------------------------------------------------
    def draw(self) -> None:
        win = self.app.stdscr
        h, w = win.getmaxyx()

        files_info = f"{len(self.loaded_files)} dosya" if self.loaded_files else ""
        think_tag = "🧠" if self.show_thinking else "·"
        title = f"◈  Single Chat — {self.model or '(model seçilmedi)'}"
        sub_bits = [think_tag]
        if files_info:
            sub_bits.append(files_info)
        sub_bits.append("Esc geri")
        sub = "   ".join(sub_bits)
        draw_header(win, title, sub,
                    curses.color_pair(C_DIM) | curses.A_DIM)

        if self.error:
            safe_addstr(win, 1, 2, self.error[: w - 4],
                        curses.color_pair(C_ERR) | curses.A_BOLD)

        if self.phase == self.PHASE_PICK:
            self._draw_picker(win, h, w)
            return

        in_height = self.IN_HEIGHT
        in_top = h - 1 - in_height
        body_top = 2
        body_h = in_top - body_top - 1

        rendered = self._render_messages(w - 4)
        total = len(rendered)
        max_scroll = max(0, total - body_h)
        self.scroll = min(max_scroll, max(self.scroll, 0))
        start = max(0, total - body_h - self.scroll)
        for i, (attr, line) in enumerate(rendered[start : start + body_h]):
            safe_addstr(win, body_top + i, 2, line, attr)

        draw_divider(win, in_top - 1, w, "─",
                     curses.color_pair(C_DIM) | curses.A_DIM)

        if self._prompting_path:
            label = "Dosya yolu: "
            label_attr = curses.color_pair(C_WARN) | curses.A_BOLD
        elif self.editor.text.startswith("/"):
            label = "/> "
            label_attr = curses.color_pair(C_ACCENT) | curses.A_BOLD
        else:
            label = "Sen: "
            label_attr = curses.color_pair(C_USER) | curses.A_BOLD
        safe_addstr(win, in_top, 2, label, label_attr)
        self.editor.draw(win, in_top, 2 + len(label),
                         w - 4 - len(label), height=in_height,
                         active=self.phase == self.PHASE_CHAT)

        ram = ram_status_text(w)
        if self.phase == self.PHASE_STREAM:
            hint = "Yanıt akıyor...   Esc iptal"
        elif self._prompting_path:
            hint = "Enter dosyayı yükle   Esc iptal"
        else:
            hint = ("Enter gönder   Ctrl+Enter satır   "
                    "Ctrl+A seç   Ctrl+C kopyala   Ctrl+V yapıştır   "
                    "Ctrl+T düşünme   /h yardım")
        draw_footer(win, hint, right_text=ram)

    def _draw_picker(self, win, h, w) -> None:
        safe_addstr(win, 2, 2, "◈ Bir model seçin:",
                    curses.color_pair(C_OK) | curses.A_BOLD)
        for i, name in enumerate(self.models):
            y = 4 + i
            if y >= h - 2:
                break
            selected = i == self.pick_idx
            if selected:
                attr = curses.color_pair(C_ACCENT) | curses.A_BOLD
                safe_addstr(win, y, 2, " " * (w - 5),
                            curses.color_pair(C_ACCENT))
                marker = " ▶ "
            else:
                attr = 0
                marker = "   "
            safe_addstr(win, y, 2, marker, attr)
            safe_addstr(win, y, 5, name, attr)
        back = "Esc geri" if self.model is None else "Esc sohbete dön"
        draw_footer(win, f"↑/↓   Enter seç   {back}",
                    right_text=ram_status_text(w))

    def _render_messages(self, width: int):
        out: list[tuple[int, str]] = []
        think_attr = curses.color_pair(C_DIM) | curses.A_DIM
        for msg in self.messages:
            role = msg["role"]
            content = msg["content"]
            thinking = msg.get("thinking", "")
            if role == "system":
                for line in wrap_text(f"• {content}", width):
                    out.append((think_attr, line))
                out.append((0, ""))
                continue
            if role == "assistant" and thinking and self.show_thinking:
                out.append((think_attr, "💭 Düşünme:"))
                for line in wrap_text(thinking, width - 2):
                    out.append((think_attr, "  " + line))
                out.append((0, ""))
            prefix = "Sen" if role == "user" else "AI"
            color = C_USER if role == "user" else C_AGENT
            attr = curses.color_pair(color) | curses.A_BOLD
            for i, line in enumerate(wrap_text(f"{prefix} ▸ {content}", width)):
                out.append((attr if i == 0 else 0, line))
            out.append((0, ""))
        if self.phase == self.PHASE_STREAM:
            if self.show_thinking and self.thinking_buf:
                text = "".join(self.thinking_buf)
                out.append((think_attr, "💭 Düşünme:"))
                for line in wrap_text(text + "▌", width - 2):
                    out.append((think_attr, "  " + line))
                out.append((0, ""))
            text = "".join(self.streaming_buf)
            for line in wrap_text(f"AI ▸ {text}▌", width):
                out.append((curses.color_pair(C_AGENT), line))
        return out

    # --- keys ---------------------------------------------------------
    def handle_key(self, key) -> None:
        from ui.main_window import MenuScreen

        if self.phase == self.PHASE_PICK:
            self._handle_picker_keys(key)
            return

        if self._prompting_path:
            self._handle_path_input(key)
            return

        if key == ALT_ENTER:
            self.editor.insert_newline()
            return

        if key_in(key, ESCAPE_KEYS):
            if self.phase == self.PHASE_STREAM:
                self._stop_streaming()
            elif not self.editor.is_empty():
                self.editor.clear()
            else:
                self.app.set_screen(MenuScreen(self.app))
            return

        if self.phase == self.PHASE_STREAM:
            return

        if key_in(key, ENTER_KEYS):
            self._submit_current()
            return

        if is_ctrl_key(key, "t"):
            self.show_thinking = not self.show_thinking
            return

        if key_eq(key, curses.KEY_PPAGE):
            self.scroll += 5
        elif key_eq(key, curses.KEY_NPAGE):
            self.scroll = max(0, self.scroll - 5)
        else:
            self.editor.handle(key)

    def _submit_current(self) -> None:
        text = self.editor.text.strip()
        if not text:
            return
        is_command = text.startswith("/") and not text.startswith("//")
        if not is_command and not self.model:
            self.error = "Önce bir model seçin; prompt girişte kalıyor."
            return
        self.editor.clear()
        if text.startswith("//"):
            self._submit_text(text[1:])
        elif text.startswith("/"):
            self._handle_command(text)
        else:
            self._submit_text(text)

    def _handle_command(self, text: str) -> None:
        body = text[1:].strip()
        parts = body.split(None, 1)
        head = parts[0].lower() if parts else ""
        arg = parts[1].strip() if len(parts) > 1 else ""

        if not head:
            self._push_system(HELP_TEXT)
        elif head in ("m", "model", "models"):
            if arg:
                if arg in self.models:
                    self.model = arg
                    self._push_system(f"Model: {arg}")
                else:
                    self._push_system(f"Model bulunamadı: {arg}")
            else:
                self._open_picker()
        elif head in ("k", "kod", "code"):
            if arg:
                self._load_code_file(arg)
            else:
                self._prompting_path = True
                self.editor.clear()
                self._push_system("Dosya yolunu gir ve Enter'a bas (Esc iptal)")
        elif head in ("klist", "files"):
            self._list_loaded_files()
        elif head in ("kclear", "clearfiles"):
            self.loaded_files = []
            self._push_system("Yüklü dosyalar temizlendi.")
        elif head in ("t", "think"):
            self.show_thinking = not self.show_thinking
            self._push_system(
                f"Düşünme süreci: {'AÇIK' if self.show_thinking else 'KAPALI'}"
            )
        elif head in ("q", "quit", "exit"):
            from ui.main_window import MenuScreen
            self.app.set_screen(MenuScreen(self.app))
        elif head in ("c", "clear", "cls"):
            self.messages = []
            self.streaming_buf = []
            self.thinking_buf = []
            self.scroll = 0
            self.chat_id = None
        elif head in ("h", "help", "?"):
            self._push_system(HELP_TEXT)
        else:
            self._push_system(f"Bilinmeyen komut: /{head}\n/h ile yardım.")

    def _push_system(self, content: str) -> None:
        self.messages.append({"role": "system", "content": content})
        self.scroll = 0

    def _open_picker(self) -> None:
        try:
            self.app.model_manager.refresh()
            self.models = self.app.model_manager.names()
        except Exception as exc:
            self._push_system(f"Modeller alınamadı: {exc}")
            return
        if not self.models:
            self._push_system("Model bulunamadı. 'ollama pull <model>' deneyin.")
            return
        self.pick_idx = (self.models.index(self.model)
                         if self.model in self.models else 0)
        self.phase = self.PHASE_PICK

    def _handle_path_input(self, key) -> None:
        if key_in(key, ESCAPE_KEYS):
            self._prompting_path = False
            self.editor.clear()
            return
        if key_in(key, ENTER_KEYS):
            path = self.editor.text.strip()
            self.editor.clear()
            self._prompting_path = False
            if path:
                self._load_code_file(path)
            return
        if key == ALT_ENTER:
            self.editor.insert_newline()
            return
        self.editor.handle(key)

    def _load_code_file(self, path: str) -> None:
        p = Path(path).expanduser()
        if not p.exists():
            self._push_system(f"✗ Dosya bulunamadı: {p}")
            return
        if p.is_dir():
            self._push_system(f"✗ Bu bir klasör: {p}")
            return
        try:
            size = p.stat().st_size
        except OSError as exc:
            self._push_system(f"✗ Erişim hatası: {exc}")
            return
        if size > 500_000:
            self._push_system(f"✗ Dosya çok büyük (>500KB): {size} bayt")
            return
        try:
            content = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            try:
                content = p.read_text(encoding="latin-1")
            except Exception as exc:
                self._push_system(f"✗ Okunamadı: {exc}")
                return
        except Exception as exc:
            self._push_system(f"✗ Okunamadı: {exc}")
            return

        for i, f in enumerate(self.loaded_files):
            if f["path"] == str(p.resolve()):
                self.loaded_files[i] = {"path": str(p.resolve()),
                                        "content": content}
                break
        else:
            self.loaded_files.append({"path": str(p.resolve()),
                                      "content": content})

        lc = content.count("\n") + 1
        self._push_system(
            f"✓ Yüklendi: {p} ({lc} satır, {size} bayt)\n"
            "Sonraki mesajlar bu kod bağlamında işlenecek."
        )

    def _list_loaded_files(self) -> None:
        if not self.loaded_files:
            self._push_system("Yüklü dosya yok.")
            return
        lines = ["Yüklü dosyalar:"]
        for f in self.loaded_files:
            lc = f["content"].count("\n") + 1
            lines.append(f"  • {f['path']}  ({lc} satır)")
        self._push_system("\n".join(lines))

    def _handle_picker_keys(self, key) -> None:
        from ui.main_window import MenuScreen
        if key_in(key, (curses.KEY_UP, "k")):
            self.pick_idx = (self.pick_idx - 1) % len(self.models)
        elif key_in(key, (curses.KEY_DOWN, "j")):
            self.pick_idx = (self.pick_idx + 1) % len(self.models)
        elif key_in(key, ENTER_KEYS):
            is_first = self.model is None
            self.model = self.models[self.pick_idx]
            self.phase = self.PHASE_CHAT
            if is_first:
                self.messages = []
                self.streaming_buf = []
                self.thinking_buf = []
                self.scroll = 0
                self.chat_id = None
        elif key_in(key, ESCAPE_KEYS):
            if self.model is None:
                self.app.set_screen(MenuScreen(self.app))
            else:
                self.phase = self.PHASE_CHAT

    def _submit_text(self, text: str) -> None:
        if not text or not self.model:
            return
        self.messages.append({"role": "user", "content": text})
        self.streaming_buf = []
        self.thinking_buf = []
        self.phase = self.PHASE_STREAM
        self.error = None
        self.stop_flag.clear()
        self.scroll = 0

        if self.chat_id is None:
            try:
                self.chat_id = self.app.history.create_chat(
                    text[:60], self.model, "single"
                )
            except Exception:
                self.chat_id = None
        if self.chat_id is not None:
            try:
                self.app.history.add_message(self.chat_id, "user", text)
            except Exception:
                pass

        api_messages = [
            {"role": m["role"], "content": m["content"]}
            for m in self.messages if m["role"] != "system"
        ]
        if self.loaded_files and api_messages and api_messages[-1]["role"] == "user":
            ctx = "\n\n".join(
                f"--- DOSYA: {f['path']} ---\n{f['content']}\n--- SON ---"
                for f in self.loaded_files
            )
            api_messages[-1] = {
                "role": "user",
                "content": (
                    f"AŞAĞIDAKİ KODU İNCELE VE TALİMATA UYGUN YANIT VER:\n\n"
                    f"{ctx}\n\nTALİMAT:\n{text}"
                ),
            }

        threading.Thread(
            target=self._worker,
            args=(self.model, api_messages, self.stop_flag,
                  self.show_thinking),
            daemon=True, name="chat-stream",
        ).start()

    def _worker(self, model: str, messages: list[dict],
                stop_flag: threading.Event, show_thinking: bool) -> None:
        try:
            content_chunks: list[str] = []
            thinking_chunks: list[str] = []
            for kind, chunk in self.app.client.chat_stream(
                model, messages,
                stop_flag=stop_flag,
                enable_thinking=show_thinking,
            ):
                if stop_flag.is_set():
                    return
                if kind == "thinking":
                    thinking_chunks.append(chunk)
                    if show_thinking:
                        self.app.events.put(("chat_thinking", chunk))
                else:
                    content_chunks.append(chunk)
                    self.app.events.put(("chat_token", chunk))
            self.app.events.put((
                "chat_done",
                "".join(content_chunks),
                "".join(thinking_chunks),
            ))
        except Exception as exc:
            self.app.events.put(("chat_error", f"{type(exc).__name__}: {exc}"))

    def _stop_streaming(self) -> None:
        if self.phase == self.PHASE_STREAM:
            self.stop_flag.set()
