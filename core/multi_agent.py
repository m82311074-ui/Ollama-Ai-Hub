"""Multi-agent pipeline: Reviewer participates in every iteration.

When a tester marks the code NEEDS_FIX, the next round runs
Reviewer (with tester feedback) → Developer → Tester again.
No iteration ever bypasses Reviewer (no 2-model-only exchange).
Thinking tokens are emitted as separate events for the UI.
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

            reviewer_on = "reviewer" in self.enabled
            effective_iter = self.max_iterations if reviewer_on else 1

            last_review = ""
            last_code = previous_code
            last_feedback = ""

            for iteration in range(1, effective_iter + 1):
                if stop_flag.is_set():
                    events.put(("cancelled", "pipeline"))
                    return

                # ===== Reviewer =====
                if reviewer_on:
                    if iteration == 1 and existing_review and follow_up:
                        review = existing_review
                        events.put(("stage_done", "reviewer", review, iteration))
                    else:
                        r_msgs = self._reviewer_messages(
                            task, last_review, last_feedback, iteration,
                        )
                        review = self._run_stage(
                            "reviewer", self.reviewer, r_msgs,
                            events, stop_flag, iteration=iteration,
                            keep_alive=0,
                        )
                        if review is None:
                            return
                        self.client.unload_model(self.models["reviewer"])
                    results["reviewer"].append(review)
                    last_review = review
                else:
                    review = "(Reviewer pasif)"
                    results["reviewer"].append(review)

                # ===== Developer =====
                if "developer" not in self.enabled:
                    break

                d_msgs = self._developer_messages(
                    task, review, last_feedback,
                    previous_code=(last_code if (iteration > 1 or follow_up)
                                   else ""),
                    follow_up=(follow_up if iteration == 1 else ""),
                )
                code = self._run_stage(
                    "developer", self.developer, d_msgs,
                    events, stop_flag, iteration=iteration,
                )
                if code is None:
                    return
                results["developer"].append(code)
                last_code = code

                # ===== Tester =====
                if "tester" not in self.enabled:
                    break

                t_msgs = self._tester_messages(task, review, code)
                tester = self._run_stage(
                    "tester", self.tester, t_msgs,
                    events, stop_flag, iteration=iteration,
                )
                if tester is None:
                    return
                results["tester"].append(tester)
                verdict = self._parse_verdict(tester)
                results["verdicts"].append(verdict)
                events.put(("verdict", iteration, verdict))

                if verdict == "PASS":
                    break
                last_feedback = tester

            events.put(("all_done", results))
        except OllamaError as exc:
            events.put(("error", str(exc)))
        except Exception as exc:
            events.put(("error", f"{type(exc).__name__}: {exc}"))
        finally:
            for name in self.enabled:
                self.client.unload_model(self.models[name])

    # --- stage runner -----------------------------------------------
    def _run_stage(self, stage: str, agent, messages: list[dict],
                   events: Queue, stop_flag: threading.Event,
                   iteration: int = 0,
                   keep_alive: int | None = None) -> str | None:
        events.put(("stage_start", stage, agent.model, iteration))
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
        events.put(("stage_done", stage, text, iteration))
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