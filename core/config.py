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
            },
            "pipeline": [
                {"id": name, "role": name, "enabled": True,
                 "model": DEFAULT_MODELS[name]}
                for name in AGENT_ORDER
            ],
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
        pipeline = loaded.get("pipeline")
        if isinstance(pipeline, list):
            cleaned = []
            used = set()
            for entry in pipeline:
                if not isinstance(entry, dict):
                    continue
                role = entry.get("role")
                ident = entry.get("id")
                if role not in AGENT_ORDER or not isinstance(ident, str) \
                        or not ident or ident in used:
                    continue
                used.add(ident)
                fallback = data["agents"][role]
                model = entry.get("model")
                cleaned.append({
                    "id": ident, "role": role,
                    "enabled": bool(entry.get("enabled", True)),
                    "model": model if isinstance(model, str) and model
                    else fallback["model"],
                })
            data["pipeline"] = cleaned
            if cleaned:
                synced_roles = set()
                for item in cleaned:
                    if item["role"] in synced_roles:
                        continue
                    data["agents"][item["role"]] = {
                        "enabled": item["enabled"], "model": item["model"]
                    }
                    synced_roles.add(item["role"])
        else:
            for entry in data["pipeline"]:
                old = data["agents"][entry["role"]]
                entry["enabled"] = old["enabled"]
                entry["model"] = old["model"]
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
        for item in self.data.get("pipeline", []):
            if item.get("role") == name:
                if enabled is not None:
                    item["enabled"] = bool(enabled)
                if model is not None:
                    item["model"] = str(model)
                break
        self.save()

    def enabled_agents(self) -> list[str]:
        return [item["role"] for item in self.pipeline()
                if item.get("enabled")]

    def pipeline(self) -> list[dict]:
        return [dict(item) for item in self.data.get("pipeline", [])]

    def add_agent(self, role: str) -> dict:
        if role not in AGENT_ORDER:
            raise ValueError(f"Bilinmeyen ajan türü: {role}")
        items = self.data.setdefault("pipeline", [])
        number = 1
        ids = {item["id"] for item in items}
        while f"{role}-{number}" in ids:
            number += 1
        item = {"id": f"{role}-{number}", "role": role,
                "enabled": True, "model": DEFAULT_MODELS[role]}
        items.append(item)
        self.save()
        return dict(item)

    def move_agent(self, index: int, offset: int) -> int:
        items = self.data.setdefault("pipeline", [])
        target = index + offset
        if 0 <= index < len(items) and 0 <= target < len(items):
            items[index], items[target] = items[target], items[index]
            self.save()
            return target
        return index

    def remove_agent(self, ident: str) -> bool:
        items = self.data.setdefault("pipeline", [])
        for index, item in enumerate(items):
            if item["id"] == ident:
                del items[index]
                self.save()
                return True
        return False

    def set_pipeline_agent(self, ident: str, *, enabled: bool | None = None,
                           model: str | None = None) -> None:
        for item in self.data.setdefault("pipeline", []):
            if item["id"] == ident:
                if enabled is not None:
                    item["enabled"] = bool(enabled)
                if model is not None:
                    item["model"] = str(model)
                primary = next((entry for entry in self.data["pipeline"]
                                if entry["role"] == item["role"]), item)
                self.data["agents"][item["role"]] = {
                    "enabled": primary["enabled"],
                    "model": primary["model"],
                }
                self.save()
                return

    def model_for(self, name: str) -> str:
        return self.data["agents"][n].get("model", "") if (n := name) in self.data["agents"] else ""
