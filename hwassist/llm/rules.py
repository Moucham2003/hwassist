"""Deterministic keyword router: a 'model' that works with no LLM installed.

It selects tools with keyword rules and renders answers with templates, so it cannot
hallucinate. It is the offline default, the fallback when a real model is unreachable,
and a convenient test double for the agent loop.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from ..render import render_answer
from ..topics import detect_tools, is_follow_up
from .base import LLMBackend, LLMResponse, ToolCall

READ_ONLY = (
    "I am read-only: I can describe this machine's hardware but I cannot run commands, "
    "change settings or read arbitrary files."
)
_COMMANDY = re.compile(r"\b(sudo|rm|cat|chmod|chown|reboot|shutdown|install|delete|kill|execute|run)\b", re.I)

HELP = (
    "I can answer questions about this machine's CPU, memory (RAM and upgrade options), "
    "storage, GPU, battery, and system/OS details. For example: \"How much RAM do I have?\" "
    "or \"Is my SSD NVMe?\""
)


class RuleBasedBackend(LLMBackend):
    name = "rules"
    deterministic = True

    def chat(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> LLMResponse:
        available = {t["function"]["name"] for t in tools}
        if messages[-1]["role"] == "tool":
            return LLMResponse(content=self._answer(messages))

        question = messages[-1]["content"]
        if _COMMANDY.search(question) and re.search(r"^\s*(?:please |can you )?(?:sudo|rm|cat|chmod|chown|reboot|shutdown|install|delete|kill|execute|run)\b", question, re.I):
            return LLMResponse(content=READ_ONLY)
        wanted = detect_tools(question)
        if not wanted and is_follow_up(question):
            wanted = self._previous_tools(messages[:-1])
        if not wanted:
            return LLMResponse(content=READ_ONLY if _COMMANDY.search(question) else HELP)
        missing = [w for w in wanted if w not in available]
        wanted = [w for w in wanted if w in available]
        if not wanted:
            names = ", ".join(m.replace("get_", "").replace("_info", "") for m in missing)
            return LLMResponse(content=f"I cannot read {names} information on this machine: the required system tools are unavailable.")
        calls = []
        for i, name in enumerate(wanted):
            args = {}
            if name == "get_memory_info" and re.search(r"slots?", question, re.I):
                args["include_empty_slots"] = True
            if name == "get_storage_info":
                device = re.search(r"\b(?:nvme\d+n\d+|[sv]d[a-z]+|mmcblk\d+)\b", question.lower())
                if device:
                    args["device"] = device.group()
            calls.append(ToolCall(name, args, f"rule_{i}"))
        return LLMResponse(tool_calls=calls)

    @staticmethod
    def _previous_tools(history: List[Dict[str, Any]]) -> List[str]:
        for m in reversed(history):
            if m["role"] == "user" and detect_tools(m["content"]):
                return detect_tools(m["content"])
            if m["role"] == "assistant" and m.get("tool_calls"):
                return [c["name"] for c in m["tool_calls"]]
        return []

    @staticmethod
    def _answer(messages: List[Dict[str, Any]]) -> str:
        last_user = max(i for i, m in enumerate(messages) if m["role"] == "user")
        results = {
            m["name"]: json.loads(m["content"])
            for m in messages[last_user + 1 :]
            if m["role"] == "tool"
        }
        return render_answer(messages[last_user]["content"], results)
