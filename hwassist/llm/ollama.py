"""Ollama backend (local by default). Uses only the standard library."""

from __future__ import annotations

from typing import Any, Dict, List

from .base import LLMBackend, LLMError, LLMResponse, parse_message
from .http import get_json, post_json

DEFAULT_HOST = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen2.5:7b"


def to_wire(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    wire: List[Dict[str, Any]] = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            wire.append(
                {
                    "role": "assistant",
                    "content": m.get("content", ""),
                    "tool_calls": [
                        {"function": {"name": c["name"], "arguments": c["arguments"]}}
                        for c in m["tool_calls"]
                    ],
                }
            )
        elif m["role"] == "tool":
            wire.append({"role": "tool", "tool_name": m["name"], "content": m["content"]})
        else:
            wire.append({"role": m["role"], "content": m["content"]})
    return wire


def list_models(host: str) -> List[str]:
    data = get_json(host.rstrip("/") + "/api/tags")
    models = (data or {}).get("models")
    if not isinstance(models, list):
        return []
    return [m["name"] for m in models if isinstance(m, dict) and isinstance(m.get("name"), str)]


class OllamaBackend(LLMBackend):
    name = "ollama"

    def __init__(self, host: str = DEFAULT_HOST, model: str = DEFAULT_MODEL, timeout: float = 180):
        self.host, self.model, self.timeout = host.rstrip("/"), model, timeout

    def chat(self, messages, tools) -> LLMResponse:
        data = post_json(
            f"{self.host}/api/chat",
            {
                "model": self.model,
                "messages": to_wire(messages),
                "tools": tools,
                "stream": False,
                "options": {"temperature": 0},
            },
            timeout=self.timeout,
        )
        msg = data.get("message")
        if not isinstance(msg, dict):
            raise LLMError("unexpected response shape from Ollama")
        return parse_message(msg)
