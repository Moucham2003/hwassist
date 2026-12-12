# hwassist

A local, read-only assistant that answers plain-language questions about a Linux machine's hardware.

```
you> Can I add more RAM, and how much?
You have 16 GB of RAM installed in 1 of 2 slots.
The firmware reports a maximum of 64 GB, so you can add up to 48 GB more: a single module of up to 32 GB fits in the free slot.
Buy compatible memory: DDR4 SODIMM (existing modules are rated 3200 MT/s).
Note: Maximum capacity comes from the firmware (SMBIOS) and can be conservative or inaccurate; confirm with the manufacturer's specification before buying.
```

The language model never guesses hardware facts and never writes shell commands. It chooses from a small set of named tools; each tool runs fixed, allow-listed, read-only commands, parses the output into structured data, and the answer is built only from that data. If something cannot be determined (no root access, missing tool, unusual hardware), the assistant says so.

## Quick start

Requires Python 3.9+ on Linux. There are no runtime dependencies.

```bash
git clone <your-repo-url> && cd linux-hardware-assistant
pip install -e .

hwassist                                   # interactive chat
hwassist -q "How much RAM do I have?"      # one question
hwassist --doctor                          # what works on this machine, and why
```

With no model installed it runs in **rules mode**, a deterministic keyword router that needs nothing and cannot hallucinate. For natural-language understanding, run a local model:

```bash
ollama pull qwen2.5:7b      # any tool-calling model works (llama3.2:3b is lighter)
hwassist                    # auto-detects Ollama on localhost
```

Other backends: `--backend openai --host http://127.0.0.1:8080/v1` for llama.cpp, vLLM or LM Studio. Non-local hosts are refused unless you pass `--allow-remote`.

### Optional: RAM slot and upgrade details

`dmidecode` needs root. Rather than running the assistant as root, install a sudoers rule that permits exactly one command:

```bash
sudo apt install dmidecode          # if missing
sudo scripts/install-sudoers.sh     # grants: dmidecode -t memory  (nothing else)
sudo scripts/install-sudoers.sh --remove
```

Without it, memory questions still work from `free` / `/proc/meminfo`; slot count and maximum capacity are reported as unknown.

## Example session

```
you> Is my SSD NVMe?
Yes, nvme0n1 is NVMe.
- nvme0n1: SAMSUNG MZVL2512HCJQ-00B00, 512 GB, NVMe SSD

you> and what about the GPU?
Graphics hardware detected (2):
- Intel Corporation Alder Lake-P GT2 [Iris Xe Graphics] (integrated)
- NVIDIA GeForce RTX 3050 Laptop GPU (discrete, 4 GB VRAM)
Note: Video memory is only reported for NVIDIA GPUs (via nvidia-smi); for integrated or AMD GPUs it is not available from these tools.
```

(Output above is from recorded fixtures in `tests/fixtures`.) In the chat, `/tools`, `/audit`, `/doctor`, `/reset` and `/help` are available; `-v` shows each tool call and its data sources.

## How it works

```
 question ──> Agent loop ──> LLM backend (Ollama / OpenAI-compatible / rules)
                 │                 │  picks a tool by name (JSON, schema-validated)
                 │                 ▼
                 │        ToolRegistry ── validates arguments, hides unavailable tools
                 │                 │
                 │                 ▼
                 │        Tool ── fixed command keys ──> Executor
                 │                                         │ allow-list, no shell, timeout,
                 │                                         │ fixed env, scoped sudo -n
                 │                 ┌───────────────────────┘
                 │                 ▼
                 │        Parser ── raw text ──> structured result {data, sources, warnings, unknown}
                 ▼
        grounded answer  (numbers checked against tool output)
```

| Tool | Sources | Answers |
| --- | --- | --- |
| `get_cpu_info` | `lscpu`, falls back to `/proc/cpuinfo` | model, cores/threads, max GHz, caches |
| `get_memory_info` | `free`, `/proc/meminfo`, `dmidecode -t memory` (scoped sudo) | installed RAM, slots, type/speed, max capacity, upgrade headroom |
| `get_storage_info` | `lsblk -J`, `df` | NVMe/SATA/HDD/USB, sizes, free space |
| `get_gpu_info` | `lspci -mm`, `nvidia-smi` | GPU model, integrated vs discrete, NVIDIA VRAM |
| `get_battery_info` | `/sys/class/power_supply` | charge, status, wear, cycles |
| `get_system_info` | `/sys/class/dmi/id`, `/etc/os-release` | vendor, model, BIOS, distro, kernel |
| `get_hardware_overview` | the above | one-line summary of everything |

## Design decisions

**Safety.** The model's output is never part of a command line. The complete set of executable commands and readable files lives in one file, [`hwassist/allowlist.py`](hwassist/allowlist.py), so the attack surface can be audited in a minute. Commands run with `shell=False`, no stdin, a 5 s timeout, a fixed environment (`LC_ALL=C`), and binaries resolved from system directories rather than `$PATH`. Tool arguments are validated against JSON schemas with strict patterns. File reads use an allow-list that excludes serial numbers and UUIDs and rejects `..` traversal. Every command and file access is recorded and visible via `/audit`.

**Permissions.** Only one command needs root. It is invoked as `sudo -n -- dmidecode -t memory`: non-interactive, with a sudoers rule limited to those exact arguments. If no rule exists the call fails immediately, is remembered, and the tool degrades to a partial answer with the missing facts listed under `unknown`.

**Accuracy.** Derived values (free slots, upgrade headroom, the largest module that fits, disk type, battery wear) are computed in code, not by the model. The system prompt requires answers to come from tool output only. If a model answers a hardware question without calling a tool it is prompted once to call one, then refused. After answering, every number in the reply is checked against the tool output; unsupported figures are flagged. Firmware-reported limits and suspected soldered RAM are surfaced as warnings instead of being stated as fact.

**Portability.** At startup each tool probes the machine and reports `full`, `degraded` or `unavailable`. Unavailable tools are not offered to the model, and the prompt tells it what is missing. Parsers handle format differences between `lsblk` versions (booleans vs `"0"/"1"`, numeric vs string sizes), `dmidecode` speed labels (`MT/s` vs `MHz`), and hybrid CPUs where cores × threads ≠ logical CPUs.

**Privacy.** Nothing leaves the machine by default: the model backend must be a loopback address unless `--allow-remote` is given. Serial numbers, MAC addresses and hostnames are never collected. Strings from firmware are sanitised (control characters stripped, length capped) before a model sees them, and the prompt treats tool output as data rather than instructions.

**Failure handling.** If the model server is unreachable or errors, the turn is answered by the deterministic renderer and the user is told. Tool errors never raise into the chat loop; they come back as structured results.

## Tests

```bash
pip install -e ".[dev]"
pytest -q
```

The suite (53 tests) runs against recorded command output in `tests/fixtures` through a `FakeExecutor`, so it needs neither root nor Linux hardware. It covers every parser including legacy formats, the allow-list and traversal attempts, sudo handling and privilege degradation, the RAM upgrade arithmetic, soldered-memory detection, the agent loop, caching, hallucination guard, model-failure fallback, and the remote-host guard.

## Project layout

```
hwassist/
  allowlist.py     every command and file the program may touch
  executor.py      the only code that spawns processes or opens files
  parsers.py       pure text -> dict functions
  tools/           one module per component, plus capability probes
  registry.py      discovery, argument validation, safe dispatch
  agent.py         tool loop, cache, grounding checks, fallback
  llm/             Ollama, OpenAI-compatible, and rules backends
  render.py        deterministic answer templates
  cli.py           chat, one-shot mode, diagnostics
scripts/install-sudoers.sh
tests/             fixtures, fake executor, 53 tests
docs/DESIGN.md     threat model and trade-offs
```

## Limitations

- Maximum RAM capacity is whatever the firmware reports; some vendors under-report it. Memory compatibility advice covers type and form factor only, not the exact chipset limits.
- Video memory for integrated and AMD GPUs is not exposed by the tools used, and is reported as unknown.
- Linux only. Containers and virtual machines often expose no SMBIOS data; the assistant says so.
- Rules mode understands keywords, not arbitrary phrasing. Use a local model for free-form questions.

## Extending

Add a tool by writing a module in `hwassist/tools/` that defines a `Tool` (schema, `run`, `capability`), registering any new commands in `allowlist.py` with fixed arguments, and adding a parser with a fixture-based test.

## License

MIT
