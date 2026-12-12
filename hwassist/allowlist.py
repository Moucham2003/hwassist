"""The complete audit surface of what hwassist is allowed to touch.

Everything the assistant can ever execute or read is declared in this one file.
Nothing the language model produces ever becomes part of a command line: the model
selects a *tool name*, a tool selects fixed *command keys* from COMMANDS, and the
argv for each key is hard-coded here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Tuple

# Binaries are resolved only from these directories, never from the caller's $PATH,
# so a poisoned PATH cannot substitute a different `lscpu` or `sudo`.
TRUSTED_DIRS: Tuple[str, ...] = (
    "/usr/bin",
    "/bin",
    "/usr/sbin",
    "/sbin",
    "/usr/local/bin",
    "/usr/local/sbin",
)

# Minimal, fixed environment. LC_ALL=C makes output locale-independent (parsers
# never have to deal with translated headings or decimal commas).
SAFE_ENV: Dict[str, str] = {
    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
    "LC_ALL": "C",
    "LANG": "C",
}


@dataclass(frozen=True)
class CommandSpec:
    key: str
    binary: str
    args: Tuple[str, ...] = ()
    privileged: bool = False
    timeout: float = 5.0


_SPECS = (
    CommandSpec("lscpu", "lscpu"),
    CommandSpec("free", "free", ("-b",)),
    CommandSpec(
        "lsblk",
        "lsblk",
        ("-J", "-b", "-o", "NAME,KNAME,SIZE,TYPE,MODEL,ROTA,TRAN,RM,FSTYPE,MOUNTPOINT"),
    ),
    CommandSpec(
        "df",
        "df",
        ("-P", "-B1", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs", "-x", "overlay"),
    ),
    CommandSpec("lspci", "lspci", ("-mm",)),
    CommandSpec(
        "nvidia_smi",
        "nvidia-smi",
        ("--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"),
    ),
    # The only privileged command. Needs root to read the SMBIOS table.
    CommandSpec("dmidecode_memory", "dmidecode", ("-t", "memory"), privileged=True),
)

COMMANDS: Dict[str, CommandSpec] = {spec.key: spec for spec in _SPECS}

# Files that may be read. Anything not matching is refused, including DMI serial
# numbers and UUIDs, which are deliberately excluded.
_ID = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_READABLE_FILE_PATTERNS = tuple(
    re.compile(p)
    for p in (
        r"^/proc/meminfo$",
        r"^/proc/cpuinfo$",
        r"^/etc/os-release$",
        r"^/sys/class/dmi/id/(sys_vendor|product_name|product_version|product_family|"
        r"board_vendor|board_name|board_version|bios_vendor|bios_version|bios_date|chassis_type)$",
        rf"^/sys/class/power_supply/{_ID}/(type|status|capacity|technology|manufacturer|"
        r"model_name|cycle_count|energy_full|energy_full_design|energy_now|charge_full|"
        r"charge_full_design|charge_now|present)$",
    )
)

# Directories whose listing may be read.
_LISTABLE_DIRS = frozenset({"/sys/class/power_supply"})


def _clean_path(path: str) -> bool:
    return (
        isinstance(path, str)
        and "\x00" not in path
        and path.startswith("/")
        and ".." not in path.split("/")
    )


def is_readable_path(path: str) -> bool:
    return _clean_path(path) and any(p.match(path) for p in _READABLE_FILE_PATTERNS)


def is_listable_dir(path: str) -> bool:
    return _clean_path(path) and path.rstrip("/") in _LISTABLE_DIRS
