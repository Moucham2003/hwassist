from __future__ import annotations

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
