from __future__ import annotations

import os
from typing import Any, Dict, Optional

from ..executor import Executor
from ..parsers import parse_os_release
from ..units import clean_text
from .base import NO_PARAMS, Capability, Tool, ToolResult

_DMI = "/sys/class/dmi/id"
CHASSIS = {
    "3": "Desktop", "4": "Low-profile desktop", "6": "Mini tower", "7": "Tower",
    "8": "Portable", "9": "Laptop", "10": "Notebook", "11": "Handheld",
    "13": "All-in-one", "14": "Sub-notebook", "15": "Space-saving PC", "30": "Tablet",
    "31": "Convertible", "32": "Detachable", "35": "Mini PC", "36": "Stick PC",
}


def _capability(ex: Executor) -> Capability:
    if ex.file_exists(f"{_DMI}/sys_vendor") or ex.file_exists("/etc/os-release"):
        return Capability("full")
    return Capability("unavailable", ["No DMI or os-release information is readable."])


def _dmi(ex: Executor, name: str) -> Optional[str]:
    return clean_text(ex.read_file(f"{_DMI}/{name}"))


def _run(ex: Executor, args: Dict[str, Any]) -> ToolResult:
    result = ToolResult()
    machine = {
        "vendor": _dmi(ex, "sys_vendor"),
        "product_name": _dmi(ex, "product_name"),
        "product_version": _dmi(ex, "product_version"),
        "product_family": _dmi(ex, "product_family"),
        "chassis": CHASSIS.get(_dmi(ex, "chassis_type") or "", None),
        "board_vendor": _dmi(ex, "board_vendor"),
        "board_name": _dmi(ex, "board_name"),
        "bios_vendor": _dmi(ex, "bios_vendor"),
        "bios_version": _dmi(ex, "bios_version"),
        "bios_date": _dmi(ex, "bios_date"),
    }
    result.sources.append(f"dir:{_DMI}")
    if not machine["vendor"] and not machine["product_name"]:
        result.unknown.append("machine_model")

    osr = parse_os_release(ex.read_file("/etc/os-release") or "")
    result.sources.append("file:/etc/os-release")
    try:
        uname = os.uname()
        kernel = {"kernel": clean_text(uname.release), "architecture": clean_text(uname.machine)}
    except AttributeError:
        kernel = {"kernel": None, "architecture": None}

    data: Dict[str, Any] = {
        "machine": machine,
        "os": {
            "name": clean_text(osr.get("PRETTY_NAME") or osr.get("NAME")),
            "id": clean_text(osr.get("ID")),
            "version_id": clean_text(osr.get("VERSION_ID")),
            **kernel,
        },
    }
    model = " ".join(p for p in (machine["vendor"], machine["product_name"]) if p)
    data["summary"] = "; ".join(
        p for p in (model or None, data["os"]["name"], f"kernel {kernel['kernel']}" if kernel["kernel"] else None) if p
    ) or "no system information available"
    result.data = data
    return result


TOOL = Tool(
    name="get_system_info",
    description=(
        "Get machine identity and software platform: manufacturer, product/model name, chassis "
        "type, motherboard, BIOS/UEFI version and date, Linux distribution, kernel version."
    ),
    parameters=NO_PARAMS,
    run=_run,
    capability=_capability,
    cache_ttl=3600,
)
