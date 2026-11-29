"""Model detection and status cache."""
from __future__ import annotations

import datetime as _dt

from .ollama_client import OllamaClient, OllamaError


def human_size(num: int) -> str:
    if not num:
        return "?"
    val = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024:
            return f"{val:.1f} {unit}"
        val /= 1024
    return f"{val:.1f} TB"


def human_time(iso: str) -> str:
    if not iso:
        return "?"
    try:
        dt = _dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso[:16]


class ModelManager:
    def __init__(self, client: OllamaClient):
        self.client = client
        self._models: list[dict] = []
        self._error: str | None = None
        self._last_refresh: _dt.datetime | None = None

    def refresh(self) -> list[dict]:
        try:
            self._models = self.client.list_models()
            self._error = None
        except OllamaError as exc:
            self._models = []
            self._error = str(exc)
        self._last_refresh = _dt.datetime.now()
        return self._models

    @property
    def models(self) -> list[dict]:
        return list(self._models)

    @property
    def last_error(self) -> str | None:
        return self._error

    @property
    def last_refresh(self) -> _dt.datetime | None:
        return self._last_refresh

    def names(self) -> list[str]:
        return [m.get("name") for m in self._models if m.get("name")]

    def is_available(self, name: str) -> bool:
        return name in self.names()

    def resolve(self, preferred: str, *keywords: str) -> str:
        if preferred in self.names():
            return preferred
        for name in self.names():
            low = name.lower()
            if all(k.lower() in low for k in keywords):
                return name
        return preferred