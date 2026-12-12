"""Tool abstraction: what the language model is allowed to ask for."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..executor import Executor


@dataclass
class ToolResult:
    """Structured, provenance-carrying result of a tool call.

    `unknown` lists facts the tool could not determine; the assistant must say so
    rather than guess. `sources` records exactly which commands/files were used.
    """

    ok: bool = True
    data: Dict[str, Any] = field(default_factory=dict)
    sources: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    unknown: List[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"ok": self.ok}
        if self.error:
            out["error"] = self.error
        if self.data:
            out["data"] = self.data
        if self.sources:
            out["sources"] = self.sources
        if self.warnings:
            out["warnings"] = self.warnings
        if self.unknown:
            out["unknown"] = self.unknown
        return out


@dataclass
class Capability:
    """How well a tool can work on this particular machine."""

    level: str  # "full" | "degraded" | "unavailable"
    notes: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: Dict[str, Any]
    run: Callable[[Executor, Dict[str, Any]], ToolResult]
    capability: Callable[[Executor], Capability]
    cache_ttl: float = 60.0  # seconds a result may be reused within a session

    def schema(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {**self.parameters, "additionalProperties": False},
            },
        }


NO_PARAMS: Dict[str, Any] = {"type": "object", "properties": {}, "required": []}
