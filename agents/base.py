from __future__ import annotations


class BaseAgent:
    NAME: str = "agent"
    SYSTEM_PROMPT: str = ""

    def __init__(self, model: str):
        self.model = model

    @property
    def name(self) -> str:
        return self.NAME