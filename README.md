# hwassist

Ask a Linux machine about its hardware from the terminal. Local models choose named inspection tools. Python runs fixed read-only probes, normalizes their output and formats the answer. No model is required for the offline rules backend.

## Try it in two minutes

Run as an ordinary Linux user with Python 3.9 or newer. Python 3.11+ is recommended. The assistant uses only the standard library at runtime.

```bash
git clone https://github.com/Moucham2003/hwassist.git
cd hwassist
python3 -m hwassist --backend rules --no-sudo --doctor
python3 -m hwassist --backend rules --no-sudo -v
```

Try these in the chat, one line at a time.

```text
How much RAM do I have?
Can I add more, and how much?
How many RAM slots are free?
Is my SSD NVMe?
And what about the GPU?
How much video memory does it have?
/evidence
/audit
/quit
```

Use native Linux to inspect your laptop. WSL, containers and VMs can expose virtual CPUs, disks and memory while hiding firmware, GPU and battery data. The assistant reports only what that environment exposes.

For an installed command and tests, use a virtual environment.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
hwassist --backend rules --no-sudo -q 'Is my SSD NVMe?' --json
python -m pytest -q
```

## Local LLM workflow

With Ollama installed and running, download a tool-capable model once and run it locally.

```bash
ollama pull qwen2.5:7b
hwassist --backend ollama --model qwen2.5:7b --no-sudo -v
```

The default auto mode checks for the requested Ollama model. Use `--backend rules` for no model requests at all. A local OpenAI-compatible server is also supported with `--backend openai --host http://127.0.0.1:8080/v1 --model local`. Only HWASSIST_API_KEY is used for this adapter. The CLI does not forward an unrelated OPENAI_API_KEY.

1. **Discover** available programs and readable files. Only usable tools appear in the model's function schemas.
2. **Select** one or more named tools. The model sees conversation history for follow-ups. Rules mode uses topic matching.
3. **Validate** the name and JSON arguments. For example, get_memory_info accepts an optional boolean include_empty_slots. get_storage_info accepts a kernel device name used only to filter parsed data. Extra keys, incorrect types and arbitrary commands fail validation.
4. **Inspect** with fixed executable paths and argument lists, shell disabled, no stdin, a fixed environment and five-second command timeouts. See [the allow-list](hwassist/allowlist.py).
5. **Normalize** results into data, sources, warnings and unknown fields. Each fresh result is cached per tool and arguments. Repeated calls within the tool's lifetime reuse the reading.
6. **Answer** using current-turn evidence. The model can return an ordered list of tool names, such as `{"order":["get_memory_info","get_gpu_info"]}`. The renderer checks the order and assembles complete answer blocks with caveats. Free-form model text cannot supply specifications. If the model fails, the assistant uses collected facts or the rules backend.

## Demonstrate the reasoning

The following example uses the recorded memory fixture in [tests/fixtures](tests/fixtures), so your laptop's answer may differ.

> **Can I add more RAM, and how much?**
>
> You have 16 GB of RAM installed in 1 of 2 slots. Firmware reports a 64 GB maximum and one free slot. That leaves 48 GB of total headroom. A 32 GB module is within that total. Check the laptop specifications for per-slot support and compatibility.

A total capacity limit cannot establish the largest compatible module. Missing or conflicting memory records suppress upgrade estimates. When SMBIOS is inaccessible the assistant can still report OS-visible memory, which may differ from installed capacity.

| Question | Named tool | Sources |
| --- | --- | --- |
| How many cores and threads? | get_cpu_info | lscpu, /proc/cpuinfo |
| How much RAM is available? | get_memory_info | free -b, /proc/meminfo, optional dmidecode |
| Is my SSD NVMe? | get_storage_info | lsblk JSON, df |
| What about GPU memory? | get_gpu_info | lspci, nvidia-smi |
| How healthy is my battery? | get_battery_info | /sys/class/power_supply |
| Which motherboard and BIOS? | get_system_info | /sys/class/dmi/id, /etc/os-release, uname |
| Show my specs | get_hardware_overview | Available component tools |

Use `/tools` for availability, `/doctor` for diagnostics, `/audit` for recorded access and `/evidence` for the last answer's normalized data. Use `/refresh` to clear cached readings while keeping the topic, or `/reset` to forget conversation and cache. The session audit remains available. For automation use `-q 'question' --json`. The JSON includes the answer, backend, notes, invocations and evidence.

## Permissions and privacy

The CLI refuses to run as root. Use `--no-sudo` to disable privileged inspection entirely. Otherwise, if dmidecode is installed, discovery may attempt the fixed memory query through noninteractive sudo. A denial produces partial results. No password prompt is needed during chat.

If you administer the laptop and need slot details, review [the optional installer](scripts/install-sudoers.sh) first. Running `sudo bash scripts/install-sudoers.sh` grants the invoking user a persistent passwordless rule for exactly `dmidecode -t memory`. Remove that rule with `sudo bash scripts/install-sudoers.sh --remove`. Neither setup step is required for the demo.

Model server URLs are checked before discovery. HTTP redirects and environment proxies are disabled. Non-loopback endpoints require `--allow-remote`. Only use a trusted local inference server with local weights for private operation. A server can itself forward data. Model requests can include conversation history, hardware models, operating system details and mount paths. Review evidence before sharing. Firmware serial numbers and asset tags are omitted by the memory parser.

## Verification and limits

The tests cover recorded Linux outputs, missing permissions, mismatched firmware records, follow-up questions, cache refresh, malformed calls, unsupported claims and local HTTP round trips for both model protocols. The protocol tests simulate model responses. They do not measure the accuracy of real model weights.

Hardware labels and firmware tables can be inaccurate. GPU type is a vendor-based heuristic. NVIDIA VRAM requires nvidia-smi. Rules mode has limited vocabulary. Unsupported questions and missing information may need a more specific question or a different data source. See [design notes](docs/DESIGN.md) for trade-offs.

MIT license.
