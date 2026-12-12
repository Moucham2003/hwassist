from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..errors import HWAssistError, PrivilegeError
from ..executor import Executor
from ..parsers import parse_dmidecode_memory, parse_free, parse_meminfo
from ..units import human_bytes
from .base import Capability, Tool, ToolResult

GIB = 1024**3
STANDARD_MODULE_GIB = (128, 64, 32, 16, 8, 4, 2, 1)
# SMBIOS form factors that usually mean memory chips soldered to the board.
SOLDERED_FORM_FACTORS = {"row of chips", "chip", "die", "unknown", "other", "proprietary card"}
_PARAMS = {
    "type": "object",
    "properties": {
        "include_empty_slots": {
            "type": "boolean",
            "description": "Also list the empty memory slots (default false).",
        }
    },
    "required": [],
}


def _capability(ex: Executor) -> Capability:
    if not (ex.has_command("free") or ex.file_exists("/proc/meminfo")):
        return Capability("unavailable", ["Memory usage cannot be read."])
    if not ex.has_command("dmidecode_memory"):
        return Capability(
            "degraded",
            ["dmidecode is not installed: slot count and maximum capacity cannot be determined."],
        )
    try:
        ex.run("dmidecode_memory")
        return Capability("full")
    except PrivilegeError as exc:
        return Capability(
            "degraded",
            [
                f"dmidecode unavailable ({exc}). Slot count, maximum capacity and module details are unknown."
            ],
        )
    except HWAssistError as exc:
        return Capability("degraded", [f"dmidecode failed ({exc}): slot details unavailable."])


def _known(value: Optional[str]) -> Optional[str]:
    if value is None or value.strip().lower() in ("unknown", "not specified", "other", "none"):
        return None
    return value


def _module_view(device: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "slot": device["locator"],
        "size": human_bytes(device["size_bytes"]),
        "type": _known(device["type"]),
        "form_factor": device["form_factor"],
        "rated_speed": _known(device["speed"]),
        "configured_speed": _known(device["configured_speed"]),
        "manufacturer": _known(device["manufacturer"]),
        "part_number": _known(device["part_number"]),
    }


def _largest_standard(headroom_bytes: int) -> Optional[str]:
    for gib in STANDARD_MODULE_GIB:
        if gib * GIB <= headroom_bytes:
            return f"{gib} GB"
    return None


def _existing_module(populated: List[Dict[str, Any]]) -> Optional[str]:
    if not populated:
        return None
    first = populated[0]
    mem_type, form = _known(first["type"]), _known(first["form_factor"])
    if not mem_type:
        return None
    label = " ".join(p for p in (mem_type, form) if p)
    speed = _known(first["speed"])
    return f"{label} (existing modules are rated {speed})" if speed else label


def _upgrade(
    populated: List[Dict[str, Any]],
    empty: List[Dict[str, Any]],
    installed: int,
    max_bytes: Optional[int],
    result: ToolResult,
) -> Dict[str, Any]:
    free, total = len(empty), len(populated) + len(empty)
    soldered = any((d["form_factor"] or "").lower() in SOLDERED_FORM_FACTORS for d in populated)
    headroom: Optional[int] = None
    if max_bytes is not None:
        headroom = max_bytes - installed
    if free == 0:
        can_add: Optional[bool] = False
    elif headroom is None:
        can_add = None
    else:
        can_add = headroom > 0
    upgrade: Dict[str, Any] = {
        "has_space_and_headroom": can_add,
        "per_slot_limit": None,
        "free_slots": free,
        "total_slots": total,
        "max_supported": human_bytes(max_bytes),
        "headroom": human_bytes(headroom),
        "example_module_within_headroom": (
            _largest_standard(headroom) if can_add and not soldered and headroom is not None else None
        ),
        "existing_module": _existing_module(populated) if not soldered else None,
        "soldered_suspected": soldered,
    }
    result.unknown.append("per_slot_capacity_limit")
    if soldered:
        result.warnings.append(
            "Some installed memory reports a soldered/unknown form factor; soldered memory "
            "cannot be upgraded."
        )
    return upgrade


def _run(ex: Executor, args: Dict[str, Any]) -> ToolResult:
    result = ToolResult()
    usage = None
    if ex.has_command("free"):
        try:
            usage = parse_free(ex.run("free").stdout)
            result.sources.append("cmd:free -b")
        except HWAssistError as exc:
            result.warnings.append(f"free failed ({exc}); used /proc/meminfo.")
    if usage is None:
        text = ex.read_file("/proc/meminfo")
        if not text:
            return ToolResult(ok=False, error="Memory usage could not be read.")
        try:
            usage = parse_meminfo(text)
        except HWAssistError as exc:
            return ToolResult(ok=False, error=str(exc))
        result.sources.append("file:/proc/meminfo")

    data: Dict[str, Any] = {
        "os_visible": {
            "total": human_bytes(usage["total_bytes"]),
            "available_now": human_bytes(usage.get("available_bytes")),
            "used_now": human_bytes(usage.get("used_bytes")),
            "swap_total": human_bytes(usage.get("swap_total_bytes")),
            "note": "Memory the OS can use; slightly below installed RAM because firmware/graphics reserve some.",
        }
    }

    dmi = None
    if ex.has_command("dmidecode_memory"):
        try:
            dmi = parse_dmidecode_memory(ex.run("dmidecode_memory").stdout)
            result.sources.append("cmd:dmidecode -t memory")
        except PrivilegeError as exc:
            result.warnings.append(f"dmidecode not run: {exc}.")
        except HWAssistError as exc:
            result.warnings.append(f"dmidecode failed: {exc}.")
    else:
        result.warnings.append("dmidecode is not installed.")

    devices = dmi["devices"] if dmi else []
    if dmi is None or not devices:
        if dmi is not None:
            result.warnings.append(
                "The firmware reported no memory devices (virtual machine or unusual platform)."
            )
        result.unknown += [
            "installed_modules",
            "total_slots",
            "free_slots",
            "max_supported_capacity",
        ]
        data["summary"] = f"{data['os_visible']['total']} visible to the OS (slot details unavailable)"
        result.data = data
        return result

    populated = [d for d in devices if d["populated"]]
    empty = [d for d in devices if d["populated"] is False]
    installed = sum(d["size_bytes"] or 0 for d in populated)
    arrays = dmi["arrays"]
    declared = [a["slots_reported"] for a in arrays]
    incomplete = (
        not populated or len(populated) + len(empty) != len(devices)
        or (declared and None not in declared and sum(declared) != len(devices))
        or any(a["use"] not in (None, "System Memory") for a in arrays)
    )
    if incomplete:
        result.warnings.append("Incomplete or inconsistent firmware memory records. Upgrade limits are unknown.")
        result.unknown.extend(["installed_capacity", "total_slots", "free_slots", "max_supported_capacity"])
        data["summary"] = f"{data['os_visible']['total']} visible to the OS"
        result.data = data
        return result
    maxima = [a["max_capacity_bytes"] for a in arrays]
    max_bytes = sum(maxima) if maxima and all(maxima) else None
    if max_bytes is not None and max_bytes < installed:
        result.warnings.append("Firmware maximum is below installed capacity. Ignoring that limit.")
        max_bytes = None
    if max_bytes is None:
        result.unknown.append("max_supported_capacity")
    else:
        result.warnings.append(
            "Maximum capacity comes from the firmware (SMBIOS) and can be conservative or "
            "inaccurate; confirm with the manufacturer's specification before buying."
        )

    data["installed"] = {
        "total": human_bytes(installed),
        "modules": [_module_view(d) for d in populated],
    }
    data["slots"] = {"total": len(devices), "used": len(populated), "free": len(empty)}
    if args.get("include_empty_slots"):
        data["empty_slots"] = [d["locator"] for d in empty]
    data["upgrade"] = _upgrade(populated, empty, installed, max_bytes, result)
    summary = f"{data['installed']['total']} installed in {len(populated)} of {len(devices)} slots"
    if max_bytes:
        summary += f"; firmware reports a {human_bytes(max_bytes)} maximum"
    data["summary"] = summary
    result.data = data
    return result


TOOL = Tool(
    name="get_memory_info",
    description=(
        "Get RAM details: installed capacity, memory slots used/free, module type and speed, "
        "maximum capacity the board supports, how much more RAM can be added, and current "
        "available memory. Use for any RAM/memory or RAM-upgrade question."
    ),
    parameters=_PARAMS,
    run=_run,
    capability=_capability,
    cache_ttl=15,
)
