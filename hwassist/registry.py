"""Tool registry: capability discovery, argument validation, and safe dispatch."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from .errors import HWAssistError
from .executor import Executor
from .parsers import parse_os_release
from .tools import ALL_TOOLS, Capability, Tool, ToolResult


def validate_arguments(schema: Dict[str, Any], args: Any) -> Dict[str, Any]:
    """Validate model-supplied arguments against a tool's JSON schema.

    Strict by design: unknown keys are rejected, types are checked, strings must match
    their declared pattern/enum. The error text is fed back to the model so it can retry.
    """
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError("arguments must be a JSON object")
    props = schema.get("properties", {})
    clean: Dict[str, Any] = {}
    for key, value in args.items():
        if value is None:
            continue
        if key not in props:
            raise ValueError(f"unexpected argument '{key}'")
        spec = props[key]
        kind = spec.get("type")
        if kind == "boolean":
            if isinstance(value, str) and value.lower() in ("true", "false"):
                value = value.lower() == "true"
            if not isinstance(value, bool):
                raise ValueError(f"'{key}' must be a boolean")
        elif kind == "string":
            if not isinstance(value, str):
                raise ValueError(f"'{key}' must be a string")
            if len(value) > spec.get("maxLength", 64):
                raise ValueError(f"'{key}' is too long")
            if "enum" in spec and value not in spec["enum"]:
                raise ValueError(f"'{key}' must be one of {spec['enum']}")
            if "pattern" in spec and not re.fullmatch(spec["pattern"], value):
                raise ValueError(f"'{key}' has an invalid format")
        elif kind == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"'{key}' must be an integer")
        else:
            raise ValueError(f"unsupported schema type for '{key}'")
        clean[key] = value
    for key in schema.get("required", []):
        if key not in clean:
            raise ValueError(f"missing required argument '{key}'")
    return clean


class ToolRegistry:
    def __init__(self, executor: Executor, tools: Optional[Sequence[Tool]] = None):
        self.executor = executor
        self._tools: Dict[str, Tool] = {t.name: t for t in (tools or ALL_TOOLS)}
        self._caps: Dict[str, Capability] = {}

    def discover(self) -> None:
        """Probe the machine once. Tools that cannot work here are never offered to the model."""
        for name, tool in self._tools.items():
            try:
                self._caps[name] = tool.capability(self.executor)
            except HWAssistError as exc:
                self._caps[name] = Capability("unavailable", [str(exc)])

    # -- introspection -------------------------------------------------------------
    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def capability(self, name: str) -> Capability:
        return self._caps.get(name, Capability("unavailable", ["not discovered"]))

    def active_tools(self) -> List[Tool]:
        return [t for n, t in self._tools.items() if self.capability(n).level != "unavailable"]

    def schemas(self) -> List[Dict[str, Any]]:
        return [t.schema() for t in self.active_tools()]

    def capability_report(self) -> str:
        lines = []
        os_text = self.executor.read_file("/etc/os-release") if self.executor.file_exists("/etc/os-release") else None
        if os_text:
            pretty = parse_os_release(os_text).get("PRETTY_NAME")
            if pretty:
                lines.append(f"Host OS: {pretty}")
        lines.append("Tools:")
        unavailable = []
        for name, tool in self._tools.items():
            cap = self.capability(name)
            if cap.level == "unavailable":
                unavailable.append(f"{name} ({'; '.join(cap.notes) or 'unavailable'})")
            else:
                note = f" - {' '.join(cap.notes)}" if cap.notes else ""
                lines.append(f"- {name}: {cap.level}{note}")
        if unavailable:
            lines.append("Unavailable on this machine (do not attempt): " + ", ".join(unavailable))
        return "\n".join(lines)

    # -- dispatch ------------------------------------------------------------------
    def call(self, name: str, arguments: Any) -> ToolResult:
        """Execute a tool. Never raises: every failure becomes a ToolResult the model can read."""
        tool = self._tools.get(name)
        if tool is None or self.capability(name).level == "unavailable":
            available = ", ".join(t.name for t in self.active_tools())
            return ToolResult(ok=False, error=f"Unknown or unavailable tool '{name}'. Available: {available}")
        try:
            clean = validate_arguments(tool.parameters, arguments)
        except ValueError as exc:
            return ToolResult(ok=False, error=f"Invalid arguments for {name}: {exc}")
        try:
            return tool.run(self.executor, clean)
        except HWAssistError as exc:
            return ToolResult(ok=False, error=str(exc))
        except Exception as exc:  # defensive: a parser bug must not crash the chat loop
            return ToolResult(ok=False, error=f"Internal error in {name}: {exc.__class__.__name__}")
