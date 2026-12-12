"""Small helpers for sizes and for sanitising strings that come from firmware."""

from __future__ import annotations

import re
from typing import Any, Optional

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SPACES = re.compile(r"\s+")
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGT]?)B\s*$", re.IGNORECASE)
_MULT = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
_NAMES = ("B", "KB", "MB", "GB", "TB", "PB")


def clean_text(value: Any, max_len: int = 120) -> Optional[str]:
    """Strip control characters, collapse whitespace and cap the length.

    Strings such as model names and vendor names originate in firmware or on
    removable devices, so they are treated as untrusted text before they are
    shown to a language model (limits the room for prompt injection).
    """
    if value is None:
        return None
    text = _SPACES.sub(" ", _CONTROL.sub(" ", str(value))).strip()
    return text[:max_len] if text else None


def parse_binary_size(text: Optional[str]) -> Optional[int]:
    """Parse sizes as printed by dmidecode ('16 GB', '16384 MB') into bytes (1024-based)."""
    match = _SIZE_RE.match(text or "")
    if not match:
        return None
    return int(float(match.group(1)) * _MULT[match.group(2).upper()])


def human_bytes(n: Optional[int], binary: bool = True) -> Optional[str]:
    """Format a byte count.

    binary=True  -> 1024-based, the convention for RAM ("16 GB").
    binary=False -> 1000-based, the convention disks are sold with ("512 GB").
    """
    if n is None:
        return None
    base = 1024.0 if binary else 1000.0
    value = float(n)
    idx = 0
    while value >= base and idx < len(_NAMES) - 1:
        value /= base
        idx += 1
    if idx == 0:
        return f"{int(value)} B"
    text = f"{value:.0f}" if value >= 100 or abs(value - round(value)) < 0.05 else f"{value:.1f}"
    return f"{text} {_NAMES[idx]}"
