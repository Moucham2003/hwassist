"""Conversation loop: model <-> tools, with caching, grounding checks and graceful fallback."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from .llm.base import LLMBackend, LLMError, ToolCall
from .llm.rules import RuleBasedBackend
from .prompts import NUDGE, UNGROUNDED, build_system_prompt
from .registry import ToolRegistry
from .render import render_answer
from .topics import detect_tools

_NUM = re.compile(r"\d+(?:\.\d+)?")
MAX_CALLS_PER_STEP = 4


@dataclass
class ToolInvocation:
    name: str
    arguments: Dict[str, Any]
    ok: bool
    cached: bool
    duration_ms: float
    sources: List[str] = field(default_factory=list)


@dataclass
class AgentReply:
    text: str
    invocations: List[ToolInvocation] = field(default_factory=list)
    backend: str = ""
    notes: List[str] = field(default_factory=list)


def unverified_numbers(answer: str, evidence: str) -> List[str]:
    """Numbers that appear in the answer but nowhere in the tool output (1.5% tolerance).

    Small integers (<=10) are ignored, as are values that differ only by a x1000 unit
    change (MHz vs GHz). This is a safety net against invented figures, not a proof.
    """
    base = [float(x) for x in _NUM.findall(evidence)]
    known = set(base) | {x / 1000 for x in base} | {x * 1000 for x in base}
    bad: List[str] = []
    for token in _NUM.findall(answer):
        value = float(token)
        if value.is_integer() and value <= 10:
            continue
        if not any(abs(value - k) <= max(0.051, 0.015 * abs(k)) for k in known):
            bad.append(token)
    return list(dict.fromkeys(bad))


class Agent:
    def __init__(
        self,
        backend: LLMBackend,
        registry: ToolRegistry,
        max_steps: int = 5,
        max_history_turns: int = 6,
        max_tool_chars: int = 8000,
        fallback: Optional[LLMBackend] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.backend = backend
        self.registry = registry
        self.max_steps = max_steps
        self.max_history_turns = max_history_turns
        self.max_tool_chars = max_tool_chars
        self.fallback = fallback or RuleBasedBackend()
        self._clock = clock
        self._history: List[List[Dict[str, Any]]] = []
        self._cache: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}

    def reset(self) -> None:
        self._history.clear()
        self._cache.clear()

    # ------------------------------------------------------------------ internals
    def _system(self) -> Dict[str, str]:
        return {"role": "system", "content": build_system_prompt(self.registry.capability_report())}

    def _flat_history(self) -> List[Dict[str, Any]]:
        return [m for turn in self._history for m in turn]

    def _invoke(self, call: ToolCall, log: List[ToolInvocation]) -> Dict[str, Any]:
        key = (call.name, json.dumps(call.arguments, sort_keys=True, default=str))
        tool = self.registry.get(call.name)
        ttl = tool.cache_ttl if tool else 0
        now = self._clock()
        hit = self._cache.get(key)
        if hit and now - hit[0] < ttl:
            result, cached, ms = hit[1], True, 0.0
        else:
            start = self._clock()
            result = self.registry.call(call.name, call.arguments).to_dict()
            ms = (self._clock() - start) * 1000
            cached = False
            if result.get("ok"):
                self._cache[key] = (now, result)
        log.append(
            ToolInvocation(call.name, call.arguments, bool(result.get("ok")), cached, ms, result.get("sources", []))
        )
        return result

    def _encode(self, result: Dict[str, Any]) -> str:
        text = json.dumps(result, separators=(",", ":"), ensure_ascii=False)
        if len(text) > self.max_tool_chars:
            text = text[: self.max_tool_chars] + '..."(truncated)"'
        return text

    @staticmethod
    def _tool_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [m for m in messages if m["role"] == "tool"]

    # --------------------------------------------------------------------- public
    def ask(self, question: str) -> AgentReply:
        turn: List[Dict[str, Any]] = [{"role": "user", "content": question}]
        log: List[ToolInvocation] = []
        notes: List[str] = []
        backend = self.backend
        schemas = self.registry.schemas()
        had_evidence = bool(self._tool_messages(self._flat_history()))
        nudged = False
        final: Optional[str] = None

        for _ in range(self.max_steps):
            context = [self._system()] + self._flat_history() + turn
            try:
                resp = backend.chat(context, schemas)
            except LLMError as exc:
                if backend is self.fallback:
                    raise
                notes.append(f"Language model unavailable ({exc}); answered in deterministic mode.")
                backend = self.fallback
                continue

            if resp.tool_calls:
                turn.append(
                    {
                        "role": "assistant",
                        "content": resp.content or "",
                        "tool_calls": [
                            {"id": c.id or f"call_{i}", "name": c.name, "arguments": c.arguments}
                            for i, c in enumerate(resp.tool_calls[:MAX_CALLS_PER_STEP])
                        ],
                    }
                )
                for i, call in enumerate(resp.tool_calls[:MAX_CALLS_PER_STEP]):
                    result = self._invoke(call, log)
                    turn.append(
                        {
                            "role": "tool",
                            "name": call.name,
                            "tool_call_id": call.id or f"call_{i}",
                            "content": self._encode(result),
                        }
                    )
                continue

            text = (resp.content or "").strip()
            grounded = had_evidence or bool(self._tool_messages(turn))
            relevant = [t for t in detect_tools(question) if self.registry.capability(t).level != "unavailable"]
            if not grounded and relevant:
                if not nudged:
                    nudged = True
                    turn.append({"role": "assistant", "content": text})
                    turn.append({"role": "user", "content": NUDGE})
                    continue
                final = UNGROUNDED
                break
            final = text
            break

        if final is None:
            results = {m["name"]: json.loads(m["content"]) for m in self._tool_messages(turn) if m["content"].startswith("{") and m["content"].endswith("}")}
            final = render_answer(question, results) or UNGROUNDED
            notes.append("The model did not finish within the step limit; showing the collected facts.")

        if not backend.deterministic:
            evidence = " ".join(m["content"] for m in self._tool_messages(self._flat_history() + turn))
            bad = unverified_numbers(final, evidence)
            if bad:
                final += f"\n\n[unverified figures, not found in system data: {', '.join(bad)}]"

        turn.append({"role": "assistant", "content": final})
        self._history.append(turn)
        del self._history[: -self.max_history_turns]
        return AgentReply(final, log, backend.name, notes)
