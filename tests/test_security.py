import subprocess

import pytest

from hwassist.allowlist import COMMANDS, is_listable_dir, is_readable_path
from hwassist.errors import CommandNotAllowed, PathNotAllowed, PrivilegeError
from hwassist.executor import Executor
from hwassist.registry import ToolRegistry, validate_arguments
from hwassist.tools import storage
from .fakes import FakeExecutor


def test_unknown_command_key_is_rejected():
    with pytest.raises(CommandNotAllowed):
        Executor().run("dmidecode; rm -rf /")


@pytest.mark.parametrize("path", [
    "/etc/shadow", "/etc/passwd", "/proc/self/environ",
    "/sys/class/dmi/id/product_serial", "/sys/class/dmi/id/product_uuid",
    "/sys/class/power_supply/../../../etc/shadow", "/proc/meminfo\x00/etc/shadow",
    "relative/path", "/sys/class/power_supply/BAT0/../../dmi/id/product_serial",
])
def test_file_reads_outside_allowlist_are_refused(path):
    assert not is_readable_path(path)
    with pytest.raises(PathNotAllowed):
        Executor().read_file(path)


def test_allowed_paths():
    assert is_readable_path("/proc/meminfo")
    assert is_readable_path("/sys/class/power_supply/BAT0/capacity")
    assert is_listable_dir("/sys/class/power_supply")
    assert not is_listable_dir("/etc")


def test_commands_run_without_shell_with_fixed_env(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen.update(argv=argv, **kw)
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    ex = Executor()
    monkeypatch.setattr(ex, "which", lambda b: "/usr/bin/" + b)
    ex.run("lscpu")
    assert isinstance(seen["argv"], list) and seen["shell"] is False
    assert seen["env"]["LC_ALL"] == "C" and "HOME" not in seen["env"]
    assert seen["timeout"] > 0 and seen["stdin"] == subprocess.DEVNULL


def test_privileged_command_goes_through_non_interactive_sudo(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="sudo: a password is required")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(Executor, "_is_root", staticmethod(lambda: False))
    ex = Executor()
    monkeypatch.setattr(ex, "which", lambda b: "/usr/sbin/" + b)
    with pytest.raises(PrivilegeError):
        ex.run("dmidecode_memory")
    assert seen["argv"][:3] == ["/usr/sbin/sudo", "-n", "--"]
    assert seen["argv"][3:] == ["/usr/sbin/dmidecode", "-t", "memory"]
    # the denial is remembered: no second sudo attempt
    seen.clear()
    with pytest.raises(PrivilegeError):
        ex.run("dmidecode_memory")
    assert not seen


def test_no_sudo_flag_blocks_privileged(monkeypatch):
    monkeypatch.setattr(Executor, "_is_root", staticmethod(lambda: False))
    ex = Executor(allow_sudo=False)
    monkeypatch.setattr(ex, "which", lambda b: "/usr/sbin/" + b)
    with pytest.raises(PrivilegeError):
        ex.run("dmidecode_memory")


def test_only_one_command_is_privileged_and_args_are_fixed():
    privileged = [k for k, s in COMMANDS.items() if s.privileged]
    assert privileged == ["dmidecode_memory"]
    assert COMMANDS["dmidecode_memory"].args == ("-t", "memory")


def test_argument_validation_rejects_injection_and_unknown_keys():
    schema = storage.TOOL.parameters
    assert validate_arguments(schema, {"device": "nvme0n1"}) == {"device": "nvme0n1"}
    for bad in ("nvme0n1; rm -rf /", "../../etc", "$(reboot)", "a" * 40):
        with pytest.raises(ValueError):
            validate_arguments(schema, {"device": bad})
    with pytest.raises(ValueError):
        validate_arguments(schema, {"cmd": "ls"})


def test_registry_never_raises_and_hides_unavailable_tools():
    ex = FakeExecutor(commands={"lscpu": "", "free": ""}, files={})
    reg = ToolRegistry(ex)
    reg.discover()
    names = {t.name for t in reg.active_tools()}
    assert "get_cpu_info" in names and "get_gpu_info" not in names
    res = reg.call("get_gpu_info", {})
    assert res.ok is False and "Unknown or unavailable" in res.error
    assert reg.call("run_shell", {"cmd": "id"}).ok is False
    assert reg.call("get_cpu_info", {"x": 1}).ok is False
