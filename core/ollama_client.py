"""Ollama HTTP transport. Standard library only."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Iterator, Optional


class OllamaError(Exception):
    """Raised for any Ollama transport or protocol failure."""


class OllamaClient:
    def __init__(self, base_url: str = "http://localhost:11434", timeout: int = 300):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    # --- low level ---------------------------------------------------
    def _open(self, method: str, path: str, payload: Optional[dict] = None):
        url = f"{self.base_url}{path}"
        data = None
        headers = {"Content-Type": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise OllamaError(f"HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise OllamaError(f"Bağlantı hatası: {exc.reason}") from exc
        except TimeoutError as exc:
            raise OllamaError(f"Zaman aşımı ({self.timeout}s)") from exc

    def _read_json(self, method: str, path: str, payload: Optional[dict] = None) -> dict:
        resp = self._open(method, path, payload)
        try:
            with resp:
                raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
        except json.JSONDecodeError as exc:
            raise OllamaError(f"Geçersiz JSON: {exc}") from exc
        except OSError as exc:
            raise OllamaError(f"Okuma hatası: {exc}") from exc

    # --- public API --------------------------------------------------
    def list_models(self) -> list[dict]:
        return self._read_json("GET", "/api/tags").get("models", [])

    def version(self) -> dict:
        return self._read_json("GET", "/api/version")

    def chat_stream(
        self,
        model: str,
        messages: list[dict],
        options: Optional[dict] = None,
        keep_alive: Optional[int] = None,
        stop_flag=None,
        enable_thinking: Optional[bool] = None,
    ) -> Iterator[tuple[str, str]]:
        """Stream tokens from /api/chat.

        Yields (kind, text) tuples where kind is 'thinking' or 'content'.

        enable_thinking:
            True  → request thinking from reasoning models (Qwen3, R1, ...)
            False → suppress thinking output
            None  → let Ollama use its default
        """
        payload = {"model": model, "messages": messages, "stream": True}
        if options:
            payload["options"] = options
        if keep_alive is not None:
            payload["keep_alive"] = keep_alive
        if enable_thinking is not None:
            payload["think"] = bool(enable_thinking)

        try:
            resp = self._open("POST", "/api/chat", payload)
        except OllamaError as exc:
            # Fallback: if Ollama rejects the `think` parameter, retry without it
            if enable_thinking is not None and "think" in str(exc).lower():
                payload.pop("think", None)
                resp = self._open("POST", "/api/chat", payload)
            else:
                raise

        try:
            with resp:
                for raw in resp:
                    if stop_flag is not None and stop_flag.is_set():
                        return
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if "error" in obj:
                        raise OllamaError(obj["error"])
                    msg = obj.get("message") or {}
                    thinking = msg.get("thinking") or ""
                    content = msg.get("content") or ""
                    if thinking:
                        yield ("thinking", thinking)
                    if content:
                        yield ("content", content)
                    if obj.get("done"):
                        return
        except OSError as exc:
            raise OllamaError(f"Stream hatası: {exc}") from exc

    def chat(self, model: str, messages: list[dict],
             options: Optional[dict] = None,
             enable_thinking: Optional[bool] = None) -> str:
        return "".join(
            text for kind, text in self.chat_stream(
                model, messages, options, enable_thinking=enable_thinking
            )
            if kind == "content"
        )

    def unload_model(self, model: str) -> bool:
        try:
            payload = {"model": model, "prompt": "", "keep_alive": 0, "stream": False}
            self._read_json("POST", "/api/generate", payload)
            return True
        except OllamaError:
            return False