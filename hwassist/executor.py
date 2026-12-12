"""Safe execution layer: the only place in the project that spawns processes or opens files."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

from .allowlist import (
    COMMANDS,
    SAFE_ENV,
    TRUSTED_DIRS,
    is_listable_dir,
    is_readable_path,
)
from .errors import (
    CommandFailed,
    CommandNotAllowed,
    PathNotAllowed,
    PrivilegeError,
    ToolUnavailable,
)

MAX_OUTPUT_CHARS = 2_000_000
MAX_FILE_BYTES = 1_048_576
_AUDIT_LIMIT = 200
_SUDO_DENIALS = (
    "a password is required",
    "is not allowed to execute",
    "is not in the sudoers",
    "may not run sudo",
    "no tty present",
    "not allowed to run sudo",
)


@dataclass
class CommandResult:
    key: str
    argv: List[str]
    stdout: str
    returncode: int
    duration_ms: float


@dataclass
class AuditRecord:
    kind: str  # "cmd" | "file" | "dir"
    target: str
    ok: bool
    detail: str = ""
    duration_ms: float = 0.0


class Executor:
    """Runs allow-listed commands and reads allow-listed files. Nothing else."""

    def __init__(self, allow_sudo: bool = True):
        self.allow_sudo = allow_sudo
        self._bin_cache: Dict[str, Optional[str]] = {}
        self._priv_denied: Dict[str, str] = {}
        self.audit: List[AuditRecord] = []

    # -- helpers -----------------------------------------------------------------
    @staticmethod
    def _is_root() -> bool:
        return hasattr(os, "geteuid") and os.geteuid() == 0

    def _record(self, rec: AuditRecord) -> None:
        self.audit.append(rec)
        if len(self.audit) > _AUDIT_LIMIT:
            del self.audit[: len(self.audit) - _AUDIT_LIMIT]

    def which(self, binary: str) -> Optional[str]:
        """Resolve a binary from TRUSTED_DIRS only (never from $PATH)."""
        if binary not in self._bin_cache:
            found = None
            for directory in TRUSTED_DIRS:
                candidate = os.path.join(directory, binary)
                if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                    found = candidate
                    break
            self._bin_cache[binary] = found
        return self._bin_cache[binary]

    def has_command(self, key: str) -> bool:
        spec = COMMANDS.get(key)
        return spec is not None and self.which(spec.binary) is not None

    # -- commands ----------------------------------------------------------------
    def run(self, key: str) -> CommandResult:
        spec = COMMANDS.get(key)
        if spec is None:
            raise CommandNotAllowed(f"'{key}' is not an allow-listed command")
        binary = self.which(spec.binary)
        if binary is None:
            raise ToolUnavailable(f"{spec.binary} is not installed")

        argv = [binary, *spec.args]
        if spec.privileged and not self.allow_sudo:
            raise PrivilegeError("privileged commands are disabled (--no-sudo)")
        if spec.privileged and not self._is_root():
            if key in self._priv_denied:
                raise PrivilegeError(self._priv_denied[key])
            sudo = self.which("sudo")
            if sudo is None:
                raise PrivilegeError("sudo is not installed")
            # -n: never prompt. Fails immediately unless a NOPASSWD rule matches.
            argv = [sudo, "-n", "--", *argv]

        start = time.monotonic()
        try:
            proc = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=spec.timeout,
                env=dict(SAFE_ENV),
                shell=False,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except subprocess.TimeoutExpired:
            self._record(AuditRecord("cmd", " ".join(argv), False, "timeout", spec.timeout * 1000))
            raise CommandFailed(f"{spec.binary} timed out after {spec.timeout:g}s")
        except OSError as exc:
            self._record(AuditRecord("cmd", " ".join(argv), False, str(exc)))
            raise CommandFailed(f"could not start {spec.binary}: {exc}")

        elapsed = (time.monotonic() - start) * 1000
        if proc.returncode != 0:
            stderr = (proc.stderr or "").strip()
            self._record(
                AuditRecord("cmd", " ".join(argv), False, f"exit {proc.returncode}", elapsed)
            )
            if spec.privileged and any(s in stderr.lower() for s in _SUDO_DENIALS):
                reason = "needs elevated privileges (no matching sudo rule)"
                self._priv_denied[key] = reason
                raise PrivilegeError(reason)
            raise CommandFailed(f"{spec.binary} exited with {proc.returncode}: {stderr[:200]}")

        self._record(AuditRecord("cmd", " ".join(argv), True, "ok", elapsed))
        return CommandResult(key, argv, proc.stdout[:MAX_OUTPUT_CHARS], 0, elapsed)

    # -- files and directories ---------------------------------------------------
    def file_exists(self, path: str) -> bool:
        return is_readable_path(path) and os.path.exists(path) and os.access(path, os.R_OK)

    def read_file(self, path: str) -> Optional[str]:
        """Return file contents, or None when the file is missing or unreadable."""
        if not is_readable_path(path):
            self._record(AuditRecord("file", path, False, "refused"))
            raise PathNotAllowed(f"reading '{path}' is not allowed")
        try:
            with open(path, "rb") as handle:
                data = handle.read(MAX_FILE_BYTES)
        except OSError as exc:
            self._record(AuditRecord("file", path, False, exc.__class__.__name__))
            return None
        self._record(AuditRecord("file", path, True, "ok"))
        return data.decode("utf-8", errors="replace").strip()

    def list_dir(self, path: str) -> List[str]:
        if not is_listable_dir(path):
            self._record(AuditRecord("dir", path, False, "refused"))
            raise PathNotAllowed(f"listing '{path}' is not allowed")
        try:
            names = sorted(os.listdir(path))
        except OSError:
            self._record(AuditRecord("dir", path, False, "unreadable"))
            return []
        self._record(AuditRecord("dir", path, True, "ok"))
        return names
