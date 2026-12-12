from __future__ import annotations

from typing import Any, Dict

from ..executor import Executor
from . import battery, cpu, gpu, memory, storage, system
from .base import NO_PARAMS, Capability, Tool, ToolResult

_PARTS = (system.TOOL, cpu.TOOL, memory.TOOL, storage.TOOL, gpu.TOOL, battery.TOOL)


def _capability(ex: Executor) -> Capability:
    return Capability("full")


def _run(ex: Executor, args: Dict[str, Any]) -> ToolResult:
    result = ToolResult()
    summary: Dict[str, Any] = {}
    for tool in _PARTS:
        key = tool.name.replace("get_", "").replace("_info", "")
        cap = tool.capability(ex)
        if cap.level == "unavailable":
            summary[key] = "unavailable. " + " ".join(cap.notes)
            result.unknown.append(tool.name)
            continue
        sub = tool.run(ex, {})
        result.sources += [s for s in sub.sources if s not in result.sources]
        summary[key] = sub.data.get("summary") if sub.ok else f"unavailable: {sub.error}"
        result.warnings += [w for w in sub.warnings if w not in result.warnings]
        result.unknown += sub.unknown
    result.data = {"summary_by_component": summary, "summary": "hardware overview"}
    return result


TOOL = Tool(
    name="get_hardware_overview",
    description=(
        "One-line summaries of every component (machine, CPU, memory, storage, GPU, battery). "
        "Use only for broad 'show me all my specs' requests; use the specific tools otherwise."
    ),
    parameters=NO_PARAMS,
    run=_run,
    capability=_capability,
    cache_ttl=15,
)
