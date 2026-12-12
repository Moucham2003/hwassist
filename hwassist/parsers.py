"""Pure functions that turn raw command output into plain dictionaries.

Nothing in this module touches the system, so every parser can be unit-tested against
recorded fixtures. Strings that originate in firmware or on removable devices pass
through clean_text() before leaving this module.
"""

from __future__ import annotations

import json
import re
import shlex
from typing import Any, Dict, List, Optional

from .errors import ParseError
from .units import clean_text, parse_binary_size


def _int(value: Any) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> Optional[float]:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _bool(value: Any) -> Optional[bool]:
    """lsblk prints booleans as true/false, 0/1 or "0"/"1" depending on the version."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes")


def _key_values(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            out.setdefault(key.strip(), value.strip())
    return out


# --------------------------------------------------------------------------- CPU
def parse_lscpu(text: str) -> Dict[str, Any]:
    kv = _key_values(text)
    if not kv:
        raise ParseError("lscpu produced no output")
    cores, sockets = _int(kv.get("Core(s) per socket")), _int(kv.get("Socket(s)"))
    max_mhz, min_mhz = _float(kv.get("CPU max MHz")), _float(kv.get("CPU min MHz"))
    flags = kv.get("Flags", "").split()
    virt = kv.get("Virtualization")
    if not virt:
        virt = "VT-x" if "vmx" in flags else "AMD-V" if "svm" in flags else None
    return {
        "model_name": clean_text(kv.get("Model name")),
        "vendor": clean_text(kv.get("Vendor ID")),
        "architecture": clean_text(kv.get("Architecture")),
        "logical_cpus": _int(kv.get("CPU(s)")),
        # physical cores = cores/socket x sockets. Threads are NOT derived from
        # cores x threads_per_core because hybrid CPUs (P+E cores) break that formula.
        "physical_cores": cores * sockets if cores and sockets else None,
        "sockets": sockets,
        "threads_per_core": _int(kv.get("Thread(s) per core")),
        "max_ghz": round(max_mhz / 1000, 2) if max_mhz else None,
        "min_ghz": round(min_mhz / 1000, 2) if min_mhz else None,
        "l1d_cache": clean_text(kv.get("L1d cache")),
        "l2_cache": clean_text(kv.get("L2 cache")),
        "l3_cache": clean_text(kv.get("L3 cache")),
        "virtualization": clean_text(virt),
        "hypervisor": clean_text(kv.get("Hypervisor vendor")),
    }


def parse_cpuinfo(text: str) -> Dict[str, Any]:
    """Fallback when lscpu is missing. Less detailed (no caches, no max frequency)."""
    model = None
    logical = 0
    cores = None
    packages = set()
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = (s.strip() for s in line.split(":", 1))
        if key == "processor":
            logical += 1
        elif key in ("model name", "Hardware", "Model") and model is None:
            model = value
        elif key == "cpu cores" and cores is None:
            cores = _int(value)
        elif key == "physical id":
            packages.add(value)
    if logical == 0:
        raise ParseError("no processors found in /proc/cpuinfo")
    sockets = len(packages) or None
    physical = cores * sockets if cores and sockets else cores
    return {
        "model_name": clean_text(model),
        "vendor": None,
        "architecture": None,
        "logical_cpus": logical,
        "physical_cores": physical,
        "sockets": sockets,
        "threads_per_core": None,
        "max_ghz": None,
        "min_ghz": None,
        "l1d_cache": None,
        "l2_cache": None,
        "l3_cache": None,
        "virtualization": None,
        "hypervisor": None,
    }


# ------------------------------------------------------------------------ memory
def parse_free(text: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    try:
        for line in text.splitlines():
            parts = line.split()
            if not parts:
                continue
            if parts[0] == "Mem:" and len(parts) >= 4:
                out["total_bytes"] = int(parts[1])
                out["used_bytes"] = int(parts[2])
                out["available_bytes"] = int(parts[6]) if len(parts) >= 7 else None
            elif parts[0] == "Swap:" and len(parts) >= 3:
                out["swap_total_bytes"] = int(parts[1])
                out["swap_used_bytes"] = int(parts[2])
    except ValueError as exc:
        raise ParseError(f"unexpected `free` output: {exc}")
    if "total_bytes" not in out:
        raise ParseError("no Mem: line in `free` output")
    return out


def parse_meminfo(text: str) -> Dict[str, Any]:
    values: Dict[str, int] = {}
    for line in text.splitlines():
        match = re.match(r"^(\w+):\s+(\d+)\s*kB", line)
        if match:
            values[match.group(1)] = int(match.group(2)) * 1024
    if "MemTotal" not in values:
        raise ParseError("MemTotal missing from /proc/meminfo")
    total = values["MemTotal"]
    available = values.get("MemAvailable")
    return {
        "total_bytes": total,
        "used_bytes": total - available if available is not None else None,
        "available_bytes": available,
        "swap_total_bytes": values.get("SwapTotal"),
        "swap_used_bytes": (
            values["SwapTotal"] - values["SwapFree"]
            if "SwapTotal" in values and "SwapFree" in values
            else None
        ),
    }


def _dmi_blocks(text: str) -> List[Dict[str, Any]]:
    blocks: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for raw in text.splitlines():
        if raw.startswith("Handle "):
            current = {"title": None, "fields": {}}
            blocks.append(current)
            continue
        if current is None or not raw.strip():
            continue
        if current["title"] is None and not raw.startswith((" ", "\t")):
            current["title"] = raw.strip()
        elif ":" in raw:
            key, value = raw.strip().split(":", 1)
            current["fields"].setdefault(key.strip(), value.strip())
    return blocks


def _speed(value: Optional[str]) -> Optional[int]:
    match = re.match(r"^\s*(\d+)\s*(MT/s|MHz)", value or "")
    return int(match.group(1)) if match else None


def parse_dmidecode_memory(text: str) -> Dict[str, Any]:
    """Parse `dmidecode -t memory`.

    Serial numbers and asset tags are intentionally never copied into the result.
    """
    arrays: List[Dict[str, Any]] = []
    devices: List[Dict[str, Any]] = []
    for block in _dmi_blocks(text):
        f = block["fields"]
        if block["title"] == "Physical Memory Array":
            arrays.append(
                {
                    "use": clean_text(f.get("Use")),
                    "max_capacity_bytes": parse_binary_size(f.get("Maximum Capacity")),
                    "slots_reported": _int(f.get("Number Of Devices")),
                    "ecc": clean_text(f.get("Error Correction Type")),
                }
            )
        elif block["title"] == "Memory Device":
            size_text = f.get("Size", "")
            size = parse_binary_size(size_text)
            if "no module installed" in size_text.lower():
                populated: Optional[bool] = False
            else:
                populated = True if size else None
            configured = f.get("Configured Memory Speed") or f.get("Configured Clock Speed")
            devices.append(
                {
                    "locator": clean_text(f.get("Locator")),
                    "populated": populated,
                    "size_bytes": size,
                    "type": clean_text(f.get("Type")),
                    "form_factor": clean_text(f.get("Form Factor")),
                    "speed": clean_text(f.get("Speed")),
                    "speed_mts": _speed(f.get("Speed")),
                    "configured_speed": clean_text(configured),
                    "manufacturer": clean_text(f.get("Manufacturer")),
                    "part_number": clean_text(f.get("Part Number")),
                }
            )
    return {"arrays": arrays, "devices": devices}


# ----------------------------------------------------------------------- storage
def classify_disk(name: str, tran: Optional[str], rota: Optional[bool]) -> str:
    tran = (tran or "").lower()
    if name.startswith("nvme") or tran == "nvme":
        return "NVMe SSD"
    if name.startswith("mmcblk"):
        return "eMMC / SD card"
    if tran == "usb":
        return "USB drive"
    if rota is True:
        return "HDD"
    if rota is False:
        return "SATA SSD" if tran in ("sata", "ata") else "SSD"
    return "Unknown type"


def _flatten_children(children: Optional[List[Dict[str, Any]]], out: List[Dict[str, Any]]) -> None:
    for child in children or []:
        out.append(
            {
                "name": clean_text(child.get("name")),
                "type": clean_text(child.get("type")),
                "size_bytes": _int(child.get("size")),
                "fstype": clean_text(child.get("fstype")),
                "mountpoint": clean_text(child.get("mountpoint")),
            }
        )
        _flatten_children(child.get("children"), out)


def parse_lsblk(text: str) -> List[Dict[str, Any]]:
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise ParseError(f"lsblk did not return valid JSON: {exc}")
    disks: List[Dict[str, Any]] = []
    for dev in raw.get("blockdevices", []):
        name = dev.get("name") or ""
        if dev.get("type") != "disk" or name.startswith(("loop", "zram", "ram")):
            continue
        rota, tran = _bool(dev.get("rota")), dev.get("tran")
        children: List[Dict[str, Any]] = []
        _flatten_children(dev.get("children"), children)
        disks.append(
            {
                "name": clean_text(name),
                "model": clean_text(dev.get("model")),
                "size_bytes": _int(dev.get("size")),
                "transport": clean_text(tran),
                "rotational": rota,
                "removable": _bool(dev.get("rm")),
                "kind": classify_disk(name, tran, rota),
                "partitions": children,
            }
        )
    return disks


def parse_df(text: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for line in text.splitlines()[1:]:
        parts = line.split(None, 5)
        if len(parts) < 6 or not parts[0].startswith("/dev/"):
            continue
        size, used, avail = _int(parts[1]), _int(parts[2]), _int(parts[3])
        if size is None or used is None or avail is None:
            continue
        rows.append(
            {
                "device": clean_text(parts[0]),
                "size_bytes": size,
                "used_bytes": used,
                "available_bytes": avail,
                "percent_used": _int(parts[4].rstrip("%")),
                "mount": clean_text(parts[5]),
            }
        )
    return rows


# --------------------------------------------------------------------------- GPU
_FLAG = re.compile(r"^-[rp][0-9a-fA-F]{2}$")


def parse_lspci_mm(text: str) -> List[Dict[str, Any]]:
    devices: List[Dict[str, Any]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            tokens = shlex.split(line)
        except ValueError:
            continue
        if len(tokens) < 4:
            continue
        fields = [t for t in tokens[1:] if not _FLAG.match(t)]
        if len(fields) < 3:
            continue
        devices.append(
            {
                "slot": clean_text(tokens[0]),
                "class": clean_text(fields[0]),
                "vendor": clean_text(fields[1]),
                "device": clean_text(fields[2]),
            }
        )
    return devices


def parse_nvidia_smi_csv(text: str) -> List[Dict[str, Any]]:
    gpus: List[Dict[str, Any]] = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        mem_mib = _int(parts[1])
        gpus.append(
            {
                "name": clean_text(parts[0]),
                "vram_bytes": mem_mib * 1024 * 1024 if mem_mib is not None else None,
                "driver_version": clean_text(parts[2]),
            }
        )
    return gpus


# ---------------------------------------------------------------------------- OS
def parse_os_release(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip().strip('"').strip("'")
    return out
