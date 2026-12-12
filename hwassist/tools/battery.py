from __future__ import annotations

from typing import Any, Dict, Optional

from ..executor import Executor
from .base import NO_PARAMS, Capability, Tool, ToolResult

_BASE = "/sys/class/power_supply"


def _capability(ex: Executor) -> Capability:
    if ex.list_dir(_BASE):
        return Capability("full")
    return Capability("unavailable", ["No power-supply information is exposed by this kernel."])


def _num(ex: Executor, name: str, attr: str) -> Optional[int]:
    text = ex.read_file(f"{_BASE}/{name}/{attr}")
    try:
        return int(text) if text else None
    except ValueError:
        return None


def _run(ex: Executor, args: Dict[str, Any]) -> ToolResult:
    result = ToolResult(sources=[f"dir:{_BASE}"])
    batteries = []
    for name in ex.list_dir(_BASE):
        if ex.read_file(f"{_BASE}/{name}/type") != "Battery":
            continue
        # Prefer energy_* (µWh); fall back to charge_* (µAh). Ratios are unit-agnostic.
        full = _num(ex, name, "energy_full")
        design = _num(ex, name, "energy_full_design")
        if not full or not design:
            full = _num(ex, name, "charge_full")
            design = _num(ex, name, "charge_full_design")
        health = round(100 * full / design, 1) if full and design else None
        entry = {
            "name": name,
            "status": ex.read_file(f"{_BASE}/{name}/status"),
            "charge_percent": _num(ex, name, "capacity"),
            "health_percent": health,
            "cycle_count": _num(ex, name, "cycle_count"),
            "technology": ex.read_file(f"{_BASE}/{name}/technology"),
            "manufacturer": ex.read_file(f"{_BASE}/{name}/manufacturer"),
            "model": ex.read_file(f"{_BASE}/{name}/model_name"),
        }
        batteries.append(entry)
        if entry["charge_percent"] is None:
            result.unknown.append(f"{name}:charge_percent")
        if health is None:
            result.unknown.append(f"{name}:health_percent")
        if entry["cycle_count"] in (None, 0):
            result.unknown.append(f"{name}:cycle_count")

    if not batteries:
        result.data = {"present": False, "batteries": [], "summary": "no battery detected"}
        return result
    first = batteries[0]
    charge = f"{first['charge_percent']}%" if first["charge_percent"] is not None else "charge unknown"
    result.data = {
        "present": True,
        "batteries": batteries,
        "summary": f"{charge} ({first['status'] or 'status unknown'})"
        + (f", health {first['health_percent']}%" if first["health_percent"] else ""),
    }
    return result


TOOL = Tool(
    name="get_battery_info",
    description=(
        "Get battery state: charge percentage, charging status, wear/health relative to design "
        "capacity, and cycle count. Reports if no battery is present."
    ),
    parameters=NO_PARAMS,
    run=_run,
    capability=_capability,
    cache_ttl=5,
)
