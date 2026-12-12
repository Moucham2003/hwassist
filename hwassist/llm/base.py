from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List


class LLMError(Exception):
    """The language-model backend failed (unreachable, bad response, timeout)."""


@dataclass
class ToolCall:
    name: str
    arguments: Dict[str, Any]
    id: str = ""


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)


def parse_message(message: Any) -> LLMResponse:
    """Decode both wire formats. Never turn malformed arguments into a valid call."""
    if not isinstance(message, dict):
        raise LLMError("Invalid model message")
    content = message.get("content")
    calls = message.get("tool_calls")
    if content is None:
        content = ""
    if calls is None:
        calls = []
    if not isinstance(content, str) or not isinstance(calls, list):
        raise LLMError("Invalid model content or tool list")
    parsed = []
    for index, item in enumerate(calls):
        fn = item.get("function") if isinstance(item, dict) else None
        if not isinstance(fn, dict):
            raise LLMError("Missing tool descriptor")
        name = fn.get("name")
        call_id = item.get("id") or f"call_{index}"
        if not isinstance(name, str) or not re.fullmatch(r"[a-z_]{1,64}", name):
            raise LLMError("Invalid tool identifier")
        args = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except (ValueError, RecursionError) as exc:
                raise LLMError("Invalid tool arguments") from exc
        if not isinstance(args, dict) or not isinstance(call_id, str):
            raise LLMError("Invalid tool call")
        parsed.append(ToolCall(name, args, call_id))
    return LLMResponse(content, parsed)


class LLMBackend:
    """Backend contract.

    Messages use one canonical shape; each backend converts it to its wire format:
      {"role": "system"|"user"|"assistant", "content": str}
      {"role": "assistant", "content": str, "tool_calls": [{"id","name","arguments"}]}
      {"role": "tool", "name": str, "tool_call_id": str, "content": str}
    `tools` are OpenAI-style function schemas.
    """

    name = "base"
    deterministic = False  # True for backends that cannot invent text

    def chat(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> LLMResponse:
        raise NotImplementedError
