# Design notes

## Threat model

| Threat | Mitigation |
| --- | --- |
| Model emits a shell string (`dmidecode; rm -rf /`) | There is no tool that accepts a command. The model supplies a tool name and schema-validated scalar arguments; argv is hard-coded per command key. |
| Argument injection through a tool parameter | The only string parameter (`device`) must fully match `^[a-z0-9]{1,16}$` and is used only to filter parsed output, never placed in argv. |
| Reading sensitive files | Reads are restricted to a regex allow-list; DMI serial/UUID, `/etc/shadow`, `/proc/self/environ` and any `..` path are refused. |
| `$PATH` hijack | Binaries are resolved from fixed system directories. The child environment is fixed. |
| Privilege escalation | The assistant runs unprivileged. One scoped sudoers rule covers `dmidecode -t memory`. `sudo -n` never prompts. |
| Prompt injection via device strings | Firmware/device strings are sanitised and length-capped; the system prompt marks tool output as data. Tools cannot change anything, which limits impact. |
| Hallucinated specifications | Tool-first rule with enforcement, code-computed derived values, local rendering of complete evidence blocks, explicit `unknown` lists. |
| Data exfiltration | Loopback-only model hosts by default; no telemetry; no network access in any tool. |

## Why not let the model call `run_command(...)`?

A command-string tool needs a filter to decide which strings are safe, and filters on shell strings are famously leaky. Named tools with fixed argv remove the problem instead of policing it, and give structured, testable output as a side benefit.

## Why a rules backend?

It makes the project useful with zero setup, provides a no-hallucination fallback when a model server dies mid-session, and gives the agent loop a deterministic test double.

## Trade-offs

- Small tool surface (seven tools) instead of an open-ended inspector: less flexible, much easier to audit.
- `dmidecode` is invoked through sudo rather than a long-running privileged daemon: simpler to install and review; a daemon would suit a packaged desktop application.
- Local templates constrain phrasing. The model orders complete results and cannot append free-form specifications. The renderer can still be wrong if the source or parser is wrong.
