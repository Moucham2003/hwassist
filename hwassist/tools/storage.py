from __future__ import annotations

from typing import Any, Dict

from ..errors import HWAssistError
from ..executor import Executor
from ..parsers import parse_df, parse_lsblk
from ..units import human_bytes
from .base import Capability, Tool, ToolResult

_PARAMS = {
    "type": "object",
    "properties": {
        "device": {
            "type": "string",
            "description": "Optional kernel device name to restrict to, e.g. 'nvme0n1' or 'sda'.",
            "pattern": "^[a-z0-9]{1,16}$",
        }
    },
    "required": [],
}


def _capability(ex: Executor) -> Capability:
    if ex.has_command("lsblk"):
        if ex.has_command("df"):
            return Capability("full")
        return Capability("degraded", ["df is missing: free space is unavailable."])
    return Capability("unavailable", ["lsblk is not installed."])


def _dec(n):
    return human_bytes(n, binary=False)


def _run(ex: Executor, args: Dict[str, Any]) -> ToolResult:
    result = ToolResult()
    try:
        disks = parse_lsblk(ex.run("lsblk").stdout)
        result.sources.append("cmd:lsblk")
    except HWAssistError as exc:
        return ToolResult(ok=False, error=f"lsblk failed: {exc}")

    filesystems = []
    if ex.has_command("df"):
        try:
            filesystems = parse_df(ex.run("df").stdout)
            result.sources.append("cmd:df")
        except HWAssistError as exc:
            result.warnings.append(f"df failed ({exc}); free space unavailable.")
            result.unknown.append("free_space")
    by_mount = {f["mount"]: f for f in filesystems}

    wanted = args.get("device")
    if wanted:
        disks = [d for d in disks if d["name"] == wanted]
        mounts = {p["mountpoint"] for d in disks for p in d["partitions"] if p["mountpoint"]}
        filesystems = [f for f in filesystems if f["mount"] in mounts or f["device"] == "/dev/" + wanted]
        if not disks:
            result.warnings.append(f"No physical disk named '{wanted}' was found.")

    view = []
    for disk in disks:
        parts = []
        for p in disk["partitions"]:
            entry = {
                "name": p["name"],
                "size": _dec(p["size_bytes"]),
                "filesystem": p["fstype"],
                "mountpoint": p["mountpoint"],
            }
            fs = by_mount.get(p["mountpoint"]) if p["mountpoint"] else None
            if fs:
                entry["used"] = _dec(fs["used_bytes"])
                entry["available"] = _dec(fs["available_bytes"])
                entry["percent_used"] = fs["percent_used"]
            parts.append(entry)
        view.append(
            {
                "name": disk["name"],
                "model": disk["model"],
                "size": _dec(disk["size_bytes"]),
                "kind": disk["kind"],
                "transport": disk["transport"],
                "removable": disk["removable"],
                "partitions": parts,
            }
        )

    data: Dict[str, Any] = {
        "disks": view,
        "filesystems": [
            {
                "mount": f["mount"],
                "device": f["device"],
                "size": _dec(f["size_bytes"]),
                "used": _dec(f["used_bytes"]),
                "available": _dec(f["available_bytes"]),
                "percent_used": f["percent_used"],
            }
            for f in filesystems
        ],
        "note": "Disk sizes use decimal units (as sold); 1 GB = 1,000,000,000 bytes.",
    }
    if view:
        data["summary"] = "; ".join(f"{d['name']}: {d['size']} {d['kind']}" for d in view)
    else:
        data["summary"] = "no physical disks reported"
    result.data = data
    return result


TOOL = Tool(
    name="get_storage_info",
    description=(
        "Get storage devices: each disk's model, size, type (NVMe SSD / SATA SSD / HDD / USB), "
        "partitions, and free/used space on mounted filesystems. Use for SSD, NVMe, disk and "
        "free-space questions."
    ),
    parameters=_PARAMS,
    run=_run,
    capability=_capability,
    cache_ttl=30,
)
