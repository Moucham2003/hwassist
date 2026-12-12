from __future__ import annotations

from typing import Any, Dict, List

from ..errors import HWAssistError
from ..executor import Executor
from ..parsers import parse_lspci_mm, parse_nvidia_smi_csv
from ..units import human_bytes
from .base import NO_PARAMS, Capability, Tool, ToolResult

GPU_CLASSES = {"VGA compatible controller", "3D controller", "Display controller"}


def _capability(ex: Executor) -> Capability:
    if ex.has_command("lspci"):
        return Capability("full")
    if ex.has_command("nvidia_smi"):
        return Capability("degraded", ["lspci is missing: only NVIDIA GPUs can be listed."])
    return Capability("unavailable", ["Neither lspci nor nvidia-smi is installed."])


def _likely_type(vendor: str) -> Any:
    v = (vendor or "").lower()
    if "intel" in v:
        return "integrated"
    if "nvidia" in v:
        return "discrete"
    return None  # AMD can be either; do not guess


def _run(ex: Executor, args: Dict[str, Any]) -> ToolResult:
    result = ToolResult()
    gpus: List[Dict[str, Any]] = []
    if ex.has_command("lspci"):
        try:
            for dev in parse_lspci_mm(ex.run("lspci").stdout):
                if dev["class"] in GPU_CLASSES:
                    gpus.append(
                        {
                            "name": f"{dev['vendor']} {dev['device']}",
                            "vendor": dev["vendor"],
                            "pci_slot": dev["slot"],
                            "likely_type": _likely_type(dev["vendor"]),
                            "vram": None,
                            "driver_version": None,
                        }
                    )
            result.sources.append("cmd:lspci -mm")
        except HWAssistError as exc:
            result.warnings.append(f"lspci failed: {exc}")

    nvidia: List[Dict[str, Any]] = []
    if ex.has_command("nvidia_smi"):
        try:
            nvidia = parse_nvidia_smi_csv(ex.run("nvidia_smi").stdout)
            result.sources.append("cmd:nvidia-smi")
        except HWAssistError as exc:
            result.warnings.append(f"nvidia-smi failed: {exc}")

    if nvidia:
        pool = list(nvidia)
        merged = False
        for gpu in gpus:
            if "nvidia" in (gpu["vendor"] or "").lower() and pool:
                n = pool.pop(0)
                gpu["name"] = n["name"] or gpu["name"]
                gpu["vram"] = human_bytes(n["vram_bytes"])
                gpu["driver_version"] = n["driver_version"]
                merged = True
        if not gpus or (pool and not merged):
            for n in pool:
                gpus.append(
                    {
                        "name": n["name"],
                        "vendor": "NVIDIA",
                        "pci_slot": None,
                        "likely_type": "discrete",
                        "vram": human_bytes(n["vram_bytes"]),
                        "driver_version": n["driver_version"],
                    }
                )

    if not gpus:
        result.warnings.append(
            "No display controller was reported (virtual machine, headless system, or SoC graphics)."
        )
    elif any(g["vram"] is None for g in gpus):
        result.warnings.append(
            "Video memory is only reported for NVIDIA GPUs (via nvidia-smi); for integrated or "
            "AMD GPUs it is not available from these tools."
        )
    result.data = {
        "gpus": gpus,
        "summary": "; ".join(g["name"] for g in gpus) if gpus else "no GPU reported",
    }
    return result


TOOL = Tool(
    name="get_gpu_info",
    description=(
        "Get graphics hardware: GPU model(s), vendor, integrated vs discrete (when known), "
        "NVIDIA video memory and driver version."
    ),
    parameters=NO_PARAMS,
    run=_run,
    capability=_capability,
    cache_ttl=3600,
)
