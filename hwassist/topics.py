"""Keyword topic detection, shared by the offline router and the grounding guard."""

from __future__ import annotations

import re
from typing import List

_I = re.I
STRONG = (
    ("get_memory_info", re.compile(r"\b(ram|swap|memory|memories|dimms?|sodimms?|ddr[2-5]?|slots?)\b", _I)),
    ("get_cpu_info", re.compile(r"\b(cpu|architecture|processor|cores?|threads?|cache|virtualization|ghz|clock speed|hyper-?threading)\b", _I)),
    ("get_storage_info", re.compile(r"\b(ssd|nvme|nvme\d+n\d+|[sv]d[a-z]|mmcblk\d+|hdd|sata|disks?|drives?|storage|partitions?|filesystems?|space)\b", _I)),
    ("get_gpu_info", re.compile(r"\b(gpu|graphics|video card|nvidia|geforce|radeon|vram|igpu)\b", _I)),
    ("get_battery_info", re.compile(r"\b(battery|batteries|charging|charge level|cycle count)\b", _I)),
    (
        "get_system_info",
        re.compile(
            r"\b(os|operating system|distro|distribution|kernel|bios|uefi|firmware|manufacturer|"
            r"vendor|motherboard|mainboard|chassis|which laptop|what laptop|laptop model)\b",
            _I,
        ),
    ),
)
WEAK_SYSTEM = re.compile(r"\b(laptop|machine|computer|system|model|pc|notebook)\b", _I)
OVERVIEW = re.compile(
    r"\b(specs?|specifications?|everything|overview|hardware summary|full report|"
    r"tell me about (my|this) (laptop|machine|computer|system|pc))\b",
    _I,
)
UPGRADE = re.compile(r"\b(upgrade|upgradeable|upgradable|expand)\b", _I)
FOLLOW_UP = re.compile(r"^\s*(and|what about|how about|also|what else|same for|then)\b", _I)
PRONOUN = re.compile(r"\b(it|that|this|those|them|they)\b", _I)


def detect_tools(question: str) -> List[str]:
    question = re.sub(r"\b(?:video|graphics|gpu) (?:ram|memory)\b", "vram", question, flags=_I)
    found = [name for name, rx in STRONG if rx.search(question)]
    if found:
        return found
    if OVERVIEW.search(question):
        return ["get_hardware_overview"]
    if UPGRADE.search(question) and not is_follow_up(question):
        return ["get_memory_info"]
    if WEAK_SYSTEM.search(question):
        return ["get_system_info"]
    return []


def is_follow_up(question: str) -> bool:
    return bool(FOLLOW_UP.search(question) or re.search(r"^(?:how much (?:more|is free)|how many are free|can I add more)\b", question, _I)) or (
        bool(PRONOUN.search(question)) and len(question.split()) <= 8
    )


def looks_like_hardware_question(question: str) -> bool:
    return bool(detect_tools(question))
