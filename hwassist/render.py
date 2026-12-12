"""Deterministic natural-language rendering of tool results.

Used by the offline (no-LLM) mode, and as the fallback whenever the language model
is unreachable or fails. The answers contain only values present in the tool data.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _cpu(q: str, d: Dict[str, Any]) -> List[str]:
    line = f"{d.get('model_name') or 'Unknown CPU'}"
    cores, threads = d.get("physical_cores"), d.get("logical_cpus")
    if cores and threads:
        line += f" with {_plural(cores, 'core')} and {_plural(threads, 'thread')}"
    elif threads:
        line += f" with {_plural(threads, 'logical CPU')}"
    if d.get("max_ghz"):
        line += f", boosting up to {d['max_ghz']} GHz"
    lines = [line + "."]
    caches = [f"{n} {d[k]}" for n, k in (("L1d", "l1d_cache"), ("L2", "l2_cache"), ("L3", "l3_cache")) if d.get(k)]
    if "cache" in q:
        lines.append("Cache: " + (", ".join(caches) or "unknown") + ".")
    if "architecture" in q:
        lines.append("Architecture: " + (d.get("architecture") or "unknown") + ".")
    if re.search(r"virtual|vm\b", q):
        lines.append("Hardware virtualization: " + (d.get("virtualization") or "unknown") + ".")
    return lines


def _memory(q: str, d: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    inst, slots, up = d.get("installed"), d.get("slots"), d.get("upgrade")
    wants_upgrade = re.search(r"\b(upgrade|add|more|expand|max|maximum|extra|increase|room|support)\b", q)
    if inst and slots:
        lines.append(f"You have {inst['total']} of RAM installed in {slots['used']} of {_plural(slots['total'], 'slot')}.")
        if "slot" in q:
            lines.append(f"Free slots: {slots['free']}.")
            if d.get("empty_slots"):
                lines.append("Empty locations: " + ", ".join(x or "unknown" for x in d["empty_slots"]) + ".")
        mods = [m for m in inst["modules"] if m.get("type")]
        if mods and not wants_upgrade:
            m = mods[0]
            speed = m.get("configured_speed") or m.get("rated_speed")
            lines.append("Type: " + " ".join(p for p in (m["type"], m.get("form_factor")) if p) + (f" at {speed}." if speed else "."))
        if wants_upgrade and up:
            if up["soldered_suspected"] and up["free_slots"] == 0:
                lines.append("The memory appears to be soldered to the board, so it most likely cannot be upgraded.")
            elif up["has_space_and_headroom"]:
                lines.append(
                    f"Firmware reports a {up['max_supported']} maximum and {up['free_slots']} free "
                    f"slot(s). That leaves {up['headroom']} of total headroom."
                )
                if up["example_module_within_headroom"]:
                    lines.append(
                        f"A {up['example_module_within_headroom']} module is within that total. "
                        "Check the laptop specifications for per-slot support and compatibility."
                    )
                if up.get("existing_module"):
                    lines.append(f"Existing memory: {up['existing_module']}.")
            elif up["free_slots"] == 0:
                msg = "All memory slots are in use, so upgrading would mean replacing existing modules."
                lines.append(msg)
            elif up["has_space_and_headroom"] is None:
                lines.append("The firmware did not report a maximum capacity, so I cannot say how much more is supported.")
            else:
                lines.append("The installed memory already meets the firmware-reported maximum.")
    else:
        osv = d["os_visible"]
        lines.append(f"The operating system sees {osv['total']} of memory.")
        if wants_upgrade:
            lines.append("I cannot confirm the slot count or upgrade limit from the available firmware data.")
    osv = d.get("os_visible", {})
    if "swap" in q:
        lines.append("Swap total: " + (osv.get("swap_total") or "unknown") + ".")
    if re.search(r"available|free|used|usage|using", q) and "slot" not in q and osv.get("available_now"):
        lines.append(f"Right now {osv['available_now']} is available ({osv.get('used_now')} in use).")
    return lines


def _storage(q: str, d: Dict[str, Any]) -> List[str]:
    disks = d.get("disks", [])
    if not disks:
        return ["No physical disks were reported."]
    lines: List[str] = []
    if "nvme" in q:
        nv = [x["name"] for x in disks if x["kind"] == "NVMe SSD"]
        lines.append(f"Yes, {', '.join(nv)} {'is' if len(nv) == 1 else 'are'} NVMe." if nv else "No NVMe drive was detected.")
    elif re.search(r"\b(ssd|hdd)\b", q):
        kinds = ", ".join(f"{x['name']} is a {x['kind']}" for x in disks)
        lines.append(kinds + ".")
    for x in disks:
        lines.append(f"- {x['name']}: {x.get('model') or 'unknown model'}, {x['size']}, {x['kind']}")
        if "partition" in q:
            for part in x["partitions"]:
                lines.append(f"  {part['name']}: {part['size'] or 'size unknown'}, {part['filesystem'] or 'filesystem unknown'}")
    if re.search(r"space|free|full|left|used|usage|available", q):
        if not d.get("filesystems"):
            lines.append("Free space could not be determined from mounted filesystems.")
        for f in d.get("filesystems", []):
            lines.append(f"- {f['mount']}: {f['available']} free of {f['size']} ({f['percent_used']}% used)")
    return lines


def _gpu(q: str, d: Dict[str, Any]) -> List[str]:
    gpus = d.get("gpus", [])
    if not gpus:
        return ["No GPU was reported on this machine."]
    out = []
    for g in gpus:
        line = f"- {g['name']}"
        extra = [x for x in (("likely " + g["likely_type"]) if g.get("likely_type") else None, f"{g['vram']} VRAM" if g.get("vram") else None) if x]
        if "driver" in q:
            extra.append("driver " + (g.get("driver_version") or "unknown"))
        out.append(line + (f" ({', '.join(extra)})" if extra else ""))
    return [f"Graphics hardware detected ({len(gpus)}):"] + out if len(gpus) > 1 else [out[0][2:] + "."]


def _battery(q: str, d: Dict[str, Any]) -> List[str]:
    if not d.get("present"):
        return ["No battery was detected (this may be a desktop)."]
    lines = []
    for b in d["batteries"]:
        charge = f"{b['charge_percent']}%" if b["charge_percent"] is not None else "charge unknown"
        line = f"{b['name']}: {charge}, {(b['status'] or 'status unknown').lower()}"
        if b.get("health_percent"):
            line += f"; holds {b['health_percent']}% of its design capacity"
        if b.get("cycle_count"):
            line += f"; {b['cycle_count']} charge cycles"
        lines.append(line + ".")
    return lines


def _system(q: str, d: Dict[str, Any]) -> List[str]:
    m, o = d["machine"], d["os"]
    model = " ".join(p for p in (m.get("vendor"), m.get("product_name")) if p)
    lines = []
    if model:
        lines.append(f"Machine: {model}" + (f" ({m['chassis']})" if m.get("chassis") else "") + ".")
    if re.search(r"board|motherboard", q):
        board = " ".join(x for x in (m.get("board_vendor"), m.get("board_name")) if x)
        lines.append("Motherboard: " + (board or "unknown") + ".")
    if m.get("bios_version"):
        lines.append(f"BIOS/UEFI: {m.get('bios_vendor') or ''} {m['bios_version']}".strip() + (f" ({m['bios_date']})." if m.get("bios_date") else "."))
    elif "bios" in q or "uefi" in q:
        lines.append("Firmware version is unavailable.")
    if o.get("name"):
        lines.append(f"OS: {o['name']}" + (f", kernel {o['kernel']}." if o.get("kernel") else "."))
    return lines


def _overview(q: str, d: Dict[str, Any]) -> List[str]:
    return [f"- {k}: {v}" for k, v in d["summary_by_component"].items()]


_RENDERERS: Dict[str, Callable[[str, Dict[str, Any]], List[str]]] = {
    "get_cpu_info": _cpu,
    "get_memory_info": _memory,
    "get_storage_info": _storage,
    "get_gpu_info": _gpu,
    "get_battery_info": _battery,
    "get_system_info": _system,
    "get_hardware_overview": _overview,
}


def render_answer(question: str, results: Dict[str, Dict[str, Any]]) -> str:
    q = (question or "").lower()
    blocks: List[str] = []
    for name, res in results.items():
        if not res.get("ok"):
            blocks.append(f"I could not read that information: {res.get('error', 'unknown error')}")
            continue
        fn = _RENDERERS.get(name)
        lines = fn(q, res.get("data", {})) if fn else [str(res.get("data", {}).get("summary", ""))]
        for w in res.get("warnings", []):
            lines.append(f"Note: {w}")
        unknown = [u for u in res.get("unknown", []) if not u.startswith("get_")]
        if unknown:
            lines.append("I cannot determine from system data: " + ", ".join(u.replace("_", " ") for u in unknown) + ".")
        blocks.append("\n".join(lines))
    return "\n\n".join(b for b in blocks if b)
