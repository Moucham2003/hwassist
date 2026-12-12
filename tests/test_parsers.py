from hwassist.parsers import (
    classify_disk, parse_cpuinfo, parse_df, parse_dmidecode_memory, parse_free,
    parse_lscpu, parse_lsblk, parse_lspci_mm, parse_meminfo, parse_nvidia_smi_csv,
    parse_os_release,
)
from hwassist.units import clean_text, human_bytes, parse_binary_size
from .fakes import fixture


def test_sizes():
    assert parse_binary_size("16 GB") == 16 * 1024**3
    assert parse_binary_size("16384 MB") == 16 * 1024**3
    assert parse_binary_size("No Module Installed") is None
    assert human_bytes(16 * 1024**3) == "16 GB"
    assert human_bytes(512110190592, binary=False) == "512 GB"
    assert human_bytes(None) is None


def test_clean_text_strips_control_chars_and_caps_length():
    assert clean_text("A\x00B\nC\x1b[31m") == "A B C [31m"
    assert len(clean_text("x" * 500)) == 120


def test_lscpu_hybrid_cpu_does_not_derive_threads_from_cores():
    cpu = parse_lscpu(fixture("lscpu.txt"))
    assert cpu["model_name"] == "12th Gen Intel(R) Core(TM) i7-1255P"
    assert cpu["physical_cores"] == 12 and cpu["logical_cpus"] == 16
    assert cpu["max_ghz"] == 4.7 and cpu["virtualization"] == "VT-x"


def test_cpuinfo_fallback():
    text = "processor\t: 0\nmodel name\t: AMD Ryzen 5\ncpu cores\t: 2\nphysical id\t: 0\n\nprocessor\t: 1\nmodel name\t: AMD Ryzen 5\n"
    cpu = parse_cpuinfo(text)
    assert cpu["logical_cpus"] == 2 and cpu["physical_cores"] == 2 and cpu["max_ghz"] is None


def test_free_and_meminfo():
    assert parse_free(fixture("free.txt"))["total_bytes"] == 16626479104
    m = parse_meminfo(fixture("meminfo"))
    assert m["total_bytes"] == 16236796 * 1024 and m["available_bytes"] == 10272264 * 1024


def test_dmidecode_installed_and_empty_slot_and_no_serials():
    dmi = parse_dmidecode_memory(fixture("dmidecode_memory.txt"))
    assert dmi["arrays"][0]["max_capacity_bytes"] == 64 * 1024**3
    first, second = dmi["devices"]
    assert first["populated"] is True and first["size_bytes"] == 16 * 1024**3
    assert first["type"] == "DDR4" and first["speed_mts"] == 3200
    assert second["populated"] is False and second["size_bytes"] is None
    assert "1A2B3C4D" not in repr(dmi)  # serial numbers are never extracted


def test_lsblk_modern_and_legacy_formats():
    disks = parse_lsblk(fixture("lsblk.json"))
    assert [d["name"] for d in disks] == ["nvme0n1"]  # loop device filtered out
    assert disks[0]["kind"] == "NVMe SSD" and len(disks[0]["partitions"]) == 2
    legacy = {d["name"]: d for d in parse_lsblk(fixture("lsblk_legacy.json"))}
    assert legacy["sda"]["kind"] == "HDD" and legacy["sda"]["size_bytes"] == 1000204886016
    assert legacy["sdb"]["kind"] == "USB drive" and legacy["sdb"]["removable"] is True


def test_classify_disk():
    assert classify_disk("sda", "sata", False) == "SATA SSD"
    assert classify_disk("mmcblk0", None, False) == "eMMC / SD card"
    assert classify_disk("vda", None, None) == "Unknown type"


def test_df_keeps_only_block_devices():
    rows = parse_df(fixture("df.txt") + "tmpfs 100 1 99 1% /run\n")
    assert [r["mount"] for r in rows] == ["/", "/boot/efi"] and rows[0]["percent_used"] == 45


def test_lspci_and_nvidia():
    devs = parse_lspci_mm(fixture("lspci_mm.txt"))
    assert devs[1]["class"] == "VGA compatible controller"
    assert devs[1]["device"] == "Alder Lake-P GT2 [Iris Xe Graphics]"
    gpu = parse_nvidia_smi_csv(fixture("nvidia_smi.txt"))[0]
    assert gpu["vram_bytes"] == 4096 * 1024 * 1024


def test_os_release():
    assert parse_os_release(fixture("os-release"))["PRETTY_NAME"] == "Ubuntu 24.04.1 LTS"
