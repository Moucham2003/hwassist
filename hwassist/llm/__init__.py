from __future__ import annotations

import ipaddress
from typing import Optional
from urllib.parse import urlparse

from .base import LLMBackend, LLMError, LLMResponse, ToolCall
from .ollama import DEFAULT_HOST as OLLAMA_HOST
from .ollama import DEFAULT_MODEL, OllamaBackend, list_models
from .openai_compat import DEFAULT_HOST as OPENAI_HOST
from .openai_compat import OpenAICompatBackend
from .rules import RuleBasedBackend


def is_loopback(url: str) -> bool:
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def create_backend(
    kind: str,
    host: Optional[str] = None,
    model: Optional[str] = None,
    allow_remote: bool = False,
    api_key: Optional[str] = None,
) -> LLMBackend:
    """Build a backend. Privacy guard: non-loopback hosts require an explicit opt-in,
    because hardware facts would leave the machine."""
    if kind == "rules":
        return RuleBasedBackend()
    if kind == "ollama":
        host = host or OLLAMA_HOST
        backend: LLMBackend = OllamaBackend(host, model or DEFAULT_MODEL)
    elif kind == "openai":
        host = host or OPENAI_HOST
        backend = OpenAICompatBackend(host, model or "local", api_key)
    else:
        raise ValueError(f"unknown backend '{kind}'")
    try:
        parts = urlparse(host)
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.username is not None or parts.query or parts.fragment
                or parts.port == 0 or any(ord(c) <= 32 or c == chr(92) for c in host)):
            raise ValueError
    except ValueError as exc:
        raise LLMError("Invalid model server URL") from exc
    if not is_loopback(host) and not allow_remote:
        raise LLMError(
            f"{host} is not a local address; hardware data would leave this machine. "
            "Pass --allow-remote to permit it."
        )
    return backend


__all__ = [
    "LLMBackend", "LLMError", "LLMResponse", "ToolCall", "RuleBasedBackend",
    "OllamaBackend", "OpenAICompatBackend", "create_backend", "is_loopback",
    "list_models", "OLLAMA_HOST", "DEFAULT_MODEL",
]
