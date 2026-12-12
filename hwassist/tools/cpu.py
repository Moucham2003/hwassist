from __future__ import annotations

from typing import Any, Dict

from ..errors import HWAssistError
from ..executor import Executor
from ..parsers import parse_cpuinfo, parse_lscpu
from .base import NO_PARAMS, Capability, Tool, ToolResult


def _capability(ex: Executor) -> Capability:
    if ex.has_command("lscpu"):
        return Capability("full")
    if ex.file_exists("/proc/cpuinfo"):
        return Capability(
            "degraded",
            ["lscpu is not installed; using /proc/cpuinfo (no cache sizes or max frequency)."],
        )
    return Capability("unavailable", ["Neither lscpu nor /proc/cpuinfo is readable."])


def _summary(info: Dict[str, Any]) -> str:
    parts = [info.get("model_name") or "Unknown CPU"]
    cores, threads = info.get("physical_cores"), info.get("logical_cpus")
    if cores and threads:
        parts.append(f"{cores} cores / {threads} threads")
    elif threads:
        parts.append(f"{threads} logical CPUs")
    if info.get("max_ghz"):
        parts.append(f"up to {info['max_ghz']} GHz")
    return ", ".join(parts)


def _run(ex: Executor, args: Dict[str, Any]) -> ToolResult:
    result = ToolResult()
    info = None
    if ex.has_command("lscpu"):
        try:
            info = parse_lscpu(ex.run("lscpu").stdout)
            result.sources.append("cmd:lscpu")
        except HWAssistError as exc:
            result.warnings.append(f"lscpu failed ({exc}); fell back to /proc/cpuinfo.")
    if info is None:
        text = ex.read_file("/proc/cpuinfo")
        if not text:
            return ToolResult(ok=False, error="CPU information could not be read.")
        try:
            info = parse_cpuinfo(text)
        except HWAssistError as exc:
            return ToolResult(ok=False, error=str(exc))
        result.sources.append("file:/proc/cpuinfo")

    for key in ("physical_cores",):
        if info.get(key) is None:
            result.unknown.append(key)
    info["summary"] = _summary(info)
    result.data = info
    return result


TOOL = Tool(
    name="get_cpu_info",
    description=(
        "Get the processor: model name, physical cores, logical threads, max clock "
        "frequency, cache sizes, architecture and virtualization support."
    ),
    parameters=NO_PARAMS,
    run=_run,
    capability=_capability,
    cache_ttl=3600,
)
