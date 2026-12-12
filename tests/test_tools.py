from hwassist.registry import ToolRegistry
from .fakes import FakeExecutor, default_commands, fixture


def call(ex, name, args=None):
    reg = ToolRegistry(ex)
    reg.discover()
    return reg.call(name, args or {})


def test_memory_upgrade_matches_the_spec_example():
    r = call(FakeExecutor(), "get_memory_info")
    assert r.ok
    d = r.data
    assert d["installed"]["total"] == "16 GB"
    assert d["slots"] == {"total": 2, "used": 1, "free": 1}
    up = d["upgrade"]
    assert up["has_space_and_headroom"] is True and up["max_supported"] == "64 GB"
    assert up["headroom"] == "48 GB" and up["example_module_within_headroom"] == "32 GB"
    assert up["existing_module"].startswith("DDR4 SODIMM")
    assert any("firmware" in w for w in r.warnings)


def test_memory_without_privileges_degrades_honestly():
    r = call(FakeExecutor(denied=("dmidecode_memory",)), "get_memory_info")
    assert r.ok and "installed" not in r.data
    assert {"total_slots", "free_slots", "max_supported_capacity"} <= set(r.unknown)
    assert r.data["os_visible"]["total"]
    assert any("dmidecode" in w for w in r.warnings)


def test_soldered_memory_is_not_reported_as_upgradable():
    cmds = default_commands()
    cmds["dmidecode_memory"] = fixture("dmidecode_soldered.txt")
    up = call(FakeExecutor(commands=cmds), "get_memory_info").data["upgrade"]
    assert up["soldered_suspected"] is True and up["has_space_and_headroom"] is False


def test_memory_falls_back_to_meminfo_when_free_missing():
    cmds = default_commands()
    del cmds["free"]
    r = call(FakeExecutor(commands=cmds), "get_memory_info")
    assert "file:/proc/meminfo" in r.sources


def test_storage_nvme_and_usage():
    d = call(FakeExecutor(), "get_storage_info").data
    disk = d["disks"][0]
    assert disk["kind"] == "NVMe SSD" and disk["size"] == "512 GB"
    root = [p for p in disk["partitions"] if p["mountpoint"] == "/"][0]
    assert root["available"] == "264 GB" and root["percent_used"] == 45


def test_storage_device_filter():
    r = call(FakeExecutor(), "get_storage_info", {"device": "sda"})
    assert r.data["disks"] == [] and r.warnings


def test_cpu_gpu_battery_system():
    ex = FakeExecutor()
    assert "i7-1255P" in call(ex, "get_cpu_info").data["summary"]
    gpus = call(ex, "get_gpu_info").data["gpus"]
    assert len(gpus) == 2
    nv = [g for g in gpus if "NVIDIA" in g["name"]][0]
    assert nv["vram"] == "4 GB" and nv["likely_type"] == "discrete"
    intel = [g for g in gpus if g["vendor"] == "Intel Corporation"][0]
    assert intel["vram"] is None and intel["likely_type"] == "integrated"
    bat = call(ex, "get_battery_info").data["batteries"][0]
    assert bat["charge_percent"] == 76 and bat["health_percent"] == 84.2 and bat["cycle_count"] == 212
    sysd = call(ex, "get_system_info").data
    assert sysd["machine"]["vendor"] == "LENOVO" and sysd["machine"]["chassis"] == "Notebook"
    assert sysd["os"]["name"] == "Ubuntu 24.04.1 LTS"


def test_desktop_with_only_ac_reports_no_battery():
    files = {"/etc/os-release": fixture("os-release"), "/sys/class/power_supply/AC/type": "Mains"}
    r = call(FakeExecutor(files=files), "get_battery_info")
    assert r.ok and r.data["present"] is False and r.data["batteries"] == []


def test_tool_is_hidden_when_kernel_exposes_no_power_supply():
    r = call(FakeExecutor(files={"/etc/os-release": fixture("os-release")}), "get_battery_info")
    assert r.ok is False and "unavailable" in r.error


def test_overview_collects_summaries():
    d = call(FakeExecutor(), "get_hardware_overview").data["summary_by_component"]
    assert {"cpu", "memory", "storage", "gpu", "battery", "system"} <= set(d)
