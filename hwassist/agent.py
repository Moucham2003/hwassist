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
from .topics import detect_tools, is_follow_up

_NUM = re.compile(r"\d+(?:\.\d+)?")
MAX_CALLS_PER_STEP = 7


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
    evidence: Dict[str, Dict[str, Any]] = field(default_factory=dict)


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

    def refresh(self) -> None:
        """Invalidate readings while retaining the conversational topic."""
        self._cache.clear()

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
        if len(text) <= self.max_tool_chars:
            return text
        # Never slice through a JSON token. Keep full evidence for local rendering.
        return json.dumps({"ok": False, "error": "Result too large for model context. Local rendering only."})

    def _expected(self, question: str) -> List[str]:
        names = detect_tools(question)
        if not names and is_follow_up(question):
            for previous in reversed(self._history):
                names = detect_tools(previous[0]["content"]) or list(
                    dict.fromkeys(m["name"] for m in previous if m["role"] == "tool")
                )
                if names:
                    break
        return names

    def ask(self, question: str) -> AgentReply:
        turn = [{"role": "user", "content": question}]
        log: List[ToolInvocation] = []
        notes: List[str] = []
        results: Dict[str, Dict[str, Any]] = {}
        backend = self.backend
        schemas = self.registry.schemas()
        expected = self._expected(question)
        nudged = False
        final = UNGROUNDED

        for _ in range(self.max_steps):
            context = [self._system()] + self._flat_history() + turn
            try:
                resp = backend.chat(context, schemas)
            except LLMError as exc:
                if backend is self.fallback:
                    raise
                notes.append(f"Language model unavailable ({exc}). Using local rules.")
                backend = self.fallback
                if results:
                    break
                # Restart from the real question, never from an internal nudge.
                turn = turn[:1]
                continue

            if resp.tool_calls:
                calls = resp.tool_calls[:MAX_CALLS_PER_STEP]
                turn.append({
                    "role": "assistant", "content": "",
                    "tool_calls": [
                        {"id": c.id or f"call_{i}", "name": c.name, "arguments": c.arguments}
                        for i, c in enumerate(calls)
                    ],
                })
                for i, call in enumerate(calls):
                    result = self._invoke(call, log)
                    results[call.name] = result
                    turn.append({
                        "role": "tool", "name": call.name,
                        "tool_call_id": call.id or f"call_{i}", "content": self._encode(result),
                    })
                if backend.deterministic:
                    break
                continue

            if backend.deterministic:
                final = resp.content
                break
            if not results and not nudged and any(self.registry.capability(n).level != "unavailable" for n in expected):
                nudged = True
                turn.append({"role": "user", "content": NUDGE})
                continue
            if results:
                # The model can order complete evidence blocks. Untrusted model prose
                # cannot introduce new specifications or remove caveats.
                try:
                    order = json.loads(resp.content)["order"]
                    if not isinstance(order, list) or sorted(order) != sorted(results):
                        raise ValueError
                    results = {name: results[name] for name in order}
                except (ValueError, TypeError, KeyError, RecursionError):
                    notes.append("Used the local renderer instead of unverified model text.")
            break
        else:
            notes.append("Tool step limit reached. Showing only the collected facts.")

        missing = [name for name in expected if name not in results]
        collected = bool(results)
        if results:
            if expected:
                results = {k: v for k, v in results.items() if k in expected}
            final = render_answer(question, results) or UNGROUNDED
        for name in missing:
            cap = self.registry.capability(name)
            component = name.removeprefix("get_").removesuffix("_info")
            if cap.level == "unavailable":
                reason = " ".join(cap.notes) or "Required tools unavailable."
                message = f"I cannot read {component} information on this machine. {reason}"
            else:
                message = f"I have no verified system data for {component} on this turn."
            if not backend.deterministic or collected:
                final = (final + "\n" + message).strip()

        turn.append({"role": "assistant", "content": final})
        self._history.append(turn)
        if self.max_history_turns <= 0:
            self._history.clear()
        else:
            del self._history[:-self.max_history_turns]
        return AgentReply(final, log, backend.name, notes, results)
