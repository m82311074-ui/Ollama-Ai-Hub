"""Persistent app config: model assignments + agent enable flags."""
from __future__ import annotations

import json
from pathlib import Path
from threading import Lock

AGENT_ORDER = ("reviewer", "developer", "tester")

DEFAULT_MODELS = {
    "reviewer": "qwen2.5-coder:7b",
    "developer": "qwen3-coder:30b",
    "tester": "phi4-mini:latest",
}


class AppConfig:
    """Ajan ayarlarını proje kökündeki config.json'da saklar."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._lock = Lock()
        self.data = self._load()

    def _default(self) -> dict:
        return {
            "agents": {
                name: {"enabled": True, "model": DEFAULT_MODELS[name]}
                for name in AGENT_ORDER
            }
        }

    def _load(self) -> dict:
        data = self._default()
        if not self.path.exists():
            return data
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return data
        for name in AGENT_ORDER:
            src = (loaded.get("agents") or {}).get(name) or {}
            dst = data["agents"][name]
            if "enabled" in src:
                dst["enabled"] = bool(src["enabled"])
            if isinstance(src.get("model"), str) and src["model"]:
                dst["model"] = src["model"]
        return data

    def save(self) -> None:
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(
                    json.dumps(self.data, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
        except Exception:
            pass

    def get(self, name: str) -> dict:
        return dict(self.data["agents"].get(
            name, {"enabled": False, "model": ""}))

    def set(self, name: str, *, enabled: bool | None = None,
            model: str | None = None) -> None:
        if name not in self.data["agents"]:
            self.data["agents"][name] = {"enabled": False, "model": ""}
        if enabled is not None:
            self.data["agents"][name]["enabled"] = bool(enabled)
        if model is not None:
            self.data["agents"][name]["model"] = str(model)
        self.save()

    def enabled_agents(self) -> list[str]:
        return [n for n in AGENT_ORDER if self.data["agents"][n].get("enabled")]

    def model_for(self, name: str) -> str:
        return self.data["agents"][n].get("model", "") if (n := name) in self.data["agents"] else ""