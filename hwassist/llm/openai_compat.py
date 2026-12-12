"""OpenAI-compatible backend: llama.cpp server, vLLM, LM Studio, or a hosted API."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .base import LLMBackend, LLMError, LLMResponse, ToolCall
from .http import post_json

DEFAULT_HOST = "http://127.0.0.1:8080/v1"


def to_wire(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    wire: List[Dict[str, Any]] = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            wire.append(
                {
                    "role": "assistant",
                    "content": m.get("content") or None,
                    "tool_calls": [
                        {
                            "id": c["id"],
                            "type": "function",
                            "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])},
                        }
                        for c in m["tool_calls"]
                    ],
                }
            )
        elif m["role"] == "tool":
            wire.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        else:
            wire.append({"role": m["role"], "content": m["content"]})
    return wire


class OpenAICompatBackend(LLMBackend):
    name = "openai"

    def __init__(self, host: str = DEFAULT_HOST, model: str = "local", api_key: Optional[str] = None, timeout: float = 180):
        self.host, self.model, self.api_key, self.timeout = host.rstrip("/"), model, api_key, timeout

    def chat(self, messages, tools) -> LLMResponse:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        data = post_json(
            f"{self.host}/chat/completions",
            {"model": self.model, "messages": to_wire(messages), "tools": tools, "temperature": 0},
            headers=headers,
            timeout=self.timeout,
        )
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("unexpected response shape from model server")
        calls = []
        for i, c in enumerate(msg.get("tool_calls") or []):
            fn = c.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            calls.append(ToolCall(name=fn.get("name", ""), arguments=args, id=c.get("id") or f"call_{i}"))
        return LLMResponse(content=msg.get("content") or "", tool_calls=calls)
