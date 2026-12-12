"""Test doubles: an Executor that serves recorded fixtures instead of touching the system."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from hwassist.allowlist import COMMANDS, is_listable_dir, is_readable_path
from hwassist.errors import CommandNotAllowed, PathNotAllowed, PrivilegeError, ToolUnavailable
from hwassist.executor import CommandResult, Executor

FIX = Path(__file__).parent / "fixtures"

DMI_FILES = {
    "/sys/class/dmi/id/sys_vendor": "LENOVO",
    "/sys/class/dmi/id/product_name": "21DH",
    "/sys/class/dmi/id/product_family": "ThinkPad X1 Carbon Gen 10",
    "/sys/class/dmi/id/chassis_type": "10",
    "/sys/class/dmi/id/bios_vendor": "LENOVO",
    "/sys/class/dmi/id/bios_version": "N3AET75W (1.50 )",
    "/sys/class/dmi/id/bios_date": "09/12/2023",
}
BATTERY_FILES = {
    "/sys/class/power_supply/BAT0/type": "Battery",
    "/sys/class/power_supply/BAT0/status": "Discharging",
    "/sys/class/power_supply/BAT0/capacity": "76",
    "/sys/class/power_supply/BAT0/energy_full": "48000000",
    "/sys/class/power_supply/BAT0/energy_full_design": "57000000",
    "/sys/class/power_supply/BAT0/cycle_count": "212",
    "/sys/class/power_supply/AC/type": "Mains",
}


def fixture(name: str) -> str:
    return (FIX / name).read_text()


def default_commands() -> Dict[str, str]:
    return {
        "lscpu": fixture("lscpu.txt"),
        "free": fixture("free.txt"),
        "lsblk": fixture("lsblk.json"),
        "df": fixture("df.txt"),
        "lspci": fixture("lspci_mm.txt"),
        "nvidia_smi": fixture("nvidia_smi.txt"),
        "dmidecode_memory": fixture("dmidecode_memory.txt"),
    }


def default_files() -> Dict[str, str]:
    files = {"/etc/os-release": fixture("os-release"), "/proc/meminfo": fixture("meminfo")}
    files.update(DMI_FILES)
    files.update(BATTERY_FILES)
    return files


class FakeExecutor(Executor):
    def __init__(
        self,
        commands: Optional[Dict[str, str]] = None,
        files: Optional[Dict[str, str]] = None,
        denied: tuple = (),
    ):
        super().__init__(allow_sudo=False)
        self.commands = default_commands() if commands is None else commands
        self.files = default_files() if files is None else files
        self.denied = set(denied)
        self.calls: List[str] = []

    def has_command(self, key: str) -> bool:
        return key in self.commands

    def run(self, key: str) -> CommandResult:
        if key not in COMMANDS:
            raise CommandNotAllowed(key)
        if key in self.denied:
            raise PrivilegeError("needs elevated privileges (no matching sudo rule)")
        if key not in self.commands:
            raise ToolUnavailable(key)
        self.calls.append(key)
        return CommandResult(key, [key], self.commands[key], 0, 0.1)

    def file_exists(self, path: str) -> bool:
        return is_readable_path(path) and path in self.files

    def read_file(self, path: str) -> Optional[str]:
        if not is_readable_path(path):
            raise PathNotAllowed(path)
        return self.files.get(path)

    def list_dir(self, path: str) -> List[str]:
        if not is_listable_dir(path):
            raise PathNotAllowed(path)
        prefix = path.rstrip("/") + "/"
        return sorted({p[len(prefix):].split("/")[0] for p in self.files if p.startswith(prefix)})
