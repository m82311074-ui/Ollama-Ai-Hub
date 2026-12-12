"""Configurable multi-agent pipeline for Reviewer, Developer and Tester roles.

Each iteration follows the enabled order saved in app configuration. When the
pipeline includes a Reviewer and Tester, a NEEDS_FIX verdict starts another
iteration. Thinking tokens are emitted separately for the UI.
"""
from __future__ import annotations

import re
import threading
from queue import Queue

from .ollama_client import OllamaClient, OllamaError
from agents.reviewer import ReviewerAgent
from agents.developer import DeveloperAgent
from agents.tester import TesterAgent

ALL_AGENTS = ("reviewer", "developer", "tester")


class MultiAgentRunner:
    def __init__(
        self,
        client: OllamaClient,
        reviewer_model: str,
        developer_model: str,
        tester_model: str,
        max_iterations: int = 2,
        enabled_agents: tuple[str, ...] | list[str] = ALL_AGENTS,
        enable_thinking: bool = True,
        pipeline: list[dict] | None = None,
    ):
        self.client = client
        self.models = {
            "reviewer": reviewer_model,
            "developer": developer_model,
            "tester": tester_model,
        }
        self.reviewer = ReviewerAgent(reviewer_model)
        self.developer = DeveloperAgent(developer_model)
        self.tester = TesterAgent(tester_model)
        self.max_iterations = max(1, int(max_iterations))
        self.enabled = set(enabled_agents) & set(ALL_AGENTS)
        self.enable_thinking = bool(enable_thinking)
        self.pipeline = [dict(item) for item in (pipeline or [
            {"id": role, "role": role, "enabled": role in self.enabled,
             "model": self.models[role]} for role in ALL_AGENTS
        ]) if item.get("enabled") and item.get("role") in ALL_AGENTS]
        agent_types = {
            "reviewer": ReviewerAgent,
            "developer": DeveloperAgent,
            "tester": TesterAgent,
        }
        self.pipeline_agents = [
            (item, agent_types[item["role"]](item.get("model") or
                                               self.models[item["role"]]))
            for item in self.pipeline
        ]

    def start(self, task: str, events: Queue, stop_flag: threading.Event,
              follow_up_context: dict | None = None) -> threading.Thread:
        thread = threading.Thread(
            target=self._run,
            args=(task, events, stop_flag, follow_up_context),
            daemon=True, name="multi-agent",
        )
        thread.start()
        return thread

    # --- internal ----------------------------------------------------
    def _run(self, task: str, events: Queue, stop_flag: threading.Event,
             follow_up_context: dict | None) -> None:
        results = {
            "reviewer": [],
            "developer": [],
            "tester": [],
            "verdicts": [],
            "active": [s for s in ALL_AGENTS if s in self.enabled],
        }
        try:
            existing_review = (follow_up_context or {}).get("reviewer", "")
            previous_code = (follow_up_context or {}).get("last_code", "")
            follow_up = (follow_up_context or {}).get("follow_up", "")

            reviewer_on = any(item["role"] == "reviewer"
                              for item, _ in self.pipeline_agents)
            tester_on = any(item["role"] == "tester"
                            for item, _ in self.pipeline_agents)
            effective_iter = (self.max_iterations
                              if reviewer_on and tester_on else 1)

            last_review = existing_review
            last_code = previous_code
            last_feedback = ""

            for iteration in range(1, effective_iter + 1):
                if stop_flag.is_set():
                    events.put(("cancelled", "pipeline"))
                    return

                verdict = "PASS"
                for position, (entry, agent) in enumerate(self.pipeline_agents):
                    role = entry["role"]
                    if role == "reviewer":
                        if iteration == 1 and existing_review and follow_up:
                            result = existing_review
                            events.put(("stage_done", role, result, iteration,
                                        entry["id"]))
                        else:
                            result = self._run_stage(
                                role, agent,
                                self._reviewer_messages(
                                    task, last_review, last_feedback, iteration),
                                events, stop_flag, iteration=iteration,
                                keep_alive=0, agent_id=entry["id"],
                            )
                        if result is None:
                            return
                        last_review = result
                    elif role == "developer":
                        result = self._run_stage(
                            role, agent,
                            self._developer_messages(
                                task, last_review, last_feedback,
                                previous_code=(last_code if
                                    (iteration > 1 or follow_up or position > 0)
                                    else ""),
                                follow_up=(follow_up if iteration == 1 else ""),
                            ), events, stop_flag, iteration=iteration,
                            agent_id=entry["id"],
                        )
                        if result is None:
                            return
                        last_code = result
                    else:
                        result = self._run_stage(
                            role, agent,
                            self._tester_messages(task, last_review, last_code),
                            events, stop_flag, iteration=iteration,
                            agent_id=entry["id"],
                        )
                        if result is None:
                            return
                        verdict = self._parse_verdict(result)
                        results["verdicts"].append(verdict)
                        events.put(("verdict", iteration, verdict))
                        last_feedback = result
                    results[role].append(result)

                if not tester_on or verdict == "PASS":
                    break

            events.put(("all_done", results))
        except OllamaError as exc:
            events.put(("error", str(exc)))
        except Exception as exc:
            events.put(("error", f"{type(exc).__name__}: {exc}"))
        finally:
            for _, agent in self.pipeline_agents:
                self.client.unload_model(agent.model)

    # --- stage runner -----------------------------------------------
    def _run_stage(self, stage: str, agent, messages: list[dict],
                   events: Queue, stop_flag: threading.Event,
                   iteration: int = 0,
                   keep_alive: int | None = None,
                   agent_id: str = "") -> str | None:
        events.put(("stage_start", stage, agent.model, iteration, agent_id))
        buf: list[str] = []
        try:
            for kind, chunk in self.client.chat_stream(
                agent.model, messages,
                keep_alive=keep_alive,
                stop_flag=stop_flag,
                enable_thinking=self.enable_thinking,
            ):
                if stop_flag.is_set():
                    events.put(("cancelled", stage))
                    return None
                if kind == "thinking":
                    events.put(("thinking_token", stage, chunk, iteration))
                else:
                    buf.append(chunk)
                    events.put(("token", stage, chunk, iteration))
        except OllamaError:
            raise
        text = "".join(buf)
        events.put(("stage_done", stage, text, iteration, agent_id))
        return text

    # --- prompts -----------------------------------------------------
    @staticmethod
    def _reviewer_messages(task: str, previous_review: str = "",
                           tester_feedback: str = "",
                           iteration: int = 1) -> list[dict]:
        parts = [f"GÖREV:\n{task}"]
        if iteration == 1:
            parts.append(
                "Bu görevi analiz et. Gereksinimleri, olası tuzakları ve en iyi "
                "yaklaşımı kısa madde işaretleriyle çıkar. Developer'a net bir "
                "plan ve öneri listesi ver."
            )
        else:
            if previous_review:
                parts.append(f"ÖNCEKİ REVIEWER ANALİZİ:\n{previous_review}")
            if tester_feedback:
                parts.append(f"TESTER GERİ BİLDİRİMİ:\n{tester_feedback}")
            parts.append(
                "Tester'ın bulduğu sorunları ve önceki planı dikkate alarak "
                "Developer için GÜNCELLENMİŞ plan ve düzeltme önerileri ver. "
                "Hangi noktaların değişmesi gerektiğini net söyle."
            )
        return [
            {"role": "system", "content": ReviewerAgent.SYSTEM_PROMPT},
            {"role": "user", "content": "\n\n".join(parts)},
        ]

    @staticmethod
    def _developer_messages(task: str, review: str, feedback: str = "",
                            previous_code: str = "",
                            follow_up: str = "") -> list[dict]:
        parts = [f"ANA GÖREV:\n{task}"]
        if review:
            parts.append(f"REVIEWER PLANI:\n{review}")
        if previous_code:
            parts.append(f"ÖNCEKİ KOD:\n{previous_code}")
        if follow_up:
            parts.append(f"KULLANICI EK TALİMATI:\n{follow_up}")
        if feedback:
            parts.append(f"TESTER GERİ BİLDİRİMİ:\n{feedback}")
        parts.append(
            "Lütfen güncel, eksiksiz ve çalışır kodu üret. "
            "Kodun TAMAMINI paylaş, kesme."
        )
        return [
            {"role": "system", "content": DeveloperAgent.SYSTEM_PROMPT},
            {"role": "user", "content": "\n\n".join(parts)},
        ]

    @staticmethod
    def _tester_messages(task: str, review: str, code: str) -> list[dict]:
        user = (
            f"GÖREV:\n{task}\n\n"
            f"REVIEWER PLANI:\n{review}\n\n"
            f"DEVELOPER ÇIKTISI:\n{code}"
        )
        return [
            {"role": "system", "content": TesterAgent.SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ]

    @staticmethod
    def _parse_verdict(text: str) -> str:
        if not text:
            return "PASS"
        m = re.search(r"VERDICT\s*[:\-]\s*(PASS|NEEDS?[_ ]?FIX)",
                      text, re.IGNORECASE)
        if m:
            v = m.group(1).upper().replace(" ", "_")
            return "NEEDS_FIX" if v.startswith("NEEDS") else "PASS"
        lower = text.lower()
        if any(kw in lower for kw in
               ("kritik hata", "ciddi hata", "düzeltilmeli", "acil düzeltme")):
            return "NEEDS_FIX"
        return "PASS"
