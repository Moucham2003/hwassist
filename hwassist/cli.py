"""Command-line interface: interactive chat, one-shot questions, and a diagnostics report."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
import os
import platform
import sys
from typing import List, Optional

from . import __version__
from .agent import Agent, AgentReply
from .executor import Executor
from .llm import (
    DEFAULT_MODEL,
    OLLAMA_HOST,
    LLMError,
    RuleBasedBackend,
    create_backend,
    list_models,
)
from .registry import ToolRegistry

HELP = """\
Commands:
  /tools    show which tools are available on this machine
  /audit    show every command and file the assistant has touched this session
  /doctor   diagnostics: privileges, tools, language-model backend
  /evidence show normalized JSON and sources for the last answer
  /refresh  discard cached readings but keep the conversation
  /reset    forget the conversation and cached results
  /help     this message
  /quit     exit
"""


def _style(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() and not os.environ.get("NO_COLOR") else text


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="hwassist",
        description="Ask questions about this Linux machine's hardware. Read-only; runs locally.",
    )
    p.add_argument("-q", "--question", help="ask one question and exit")
    p.add_argument("--backend", choices=["auto", "ollama", "openai", "rules"], default="auto",
                   help="language-model backend (default: auto = Ollama if reachable, else rules)")
    p.add_argument("--model", default=os.environ.get("HWASSIST_MODEL"), help=f"model name (default {DEFAULT_MODEL})")
    p.add_argument("--host", default=os.environ.get("HWASSIST_HOST"), help="model server URL")
    p.add_argument("--allow-remote", action="store_true", help="permit a non-local model server (hardware data leaves this machine)")
    p.add_argument("--no-sudo", action="store_true", help="never try privileged commands")
    p.add_argument("--doctor", action="store_true", help="print diagnostics and exit")
    p.add_argument("-v", "--verbose", action="store_true", help="show tool calls and their sources")
    p.add_argument("--json", action="store_true", help="with -q, emit answer, tool trace and evidence as JSON")
    p.add_argument("--version", action="version", version=f"hwassist {__version__}")
    return p


def select_backend(args, say=print):
    kind = args.backend
    if kind == "auto":
        host = args.host or OLLAMA_HOST
        model = args.model or DEFAULT_MODEL
        candidate = create_backend("ollama", host, model, args.allow_remote)
        models = list_models(host)
        if model in models or (":" not in model and model + ":latest" in models):
            return candidate
        if models:
            say(f"Ollama is running but model '{model}' is not installed (try: ollama pull {model}). Using offline rules mode.")
        else:
            say("No local language model found (Ollama not reachable). Using offline rules mode.")
        return RuleBasedBackend()
    return create_backend(
        kind, args.host, args.model, args.allow_remote,
        api_key=os.environ.get("HWASSIST_API_KEY"),
    )


def doctor(registry: ToolRegistry, backend, executor: Executor) -> str:
    lines = [
        f"hwassist {__version__}",
        f"Platform : {platform.system()} {platform.machine()}, Python {platform.python_version()}",
        f"Running as root: {'yes (not recommended)' if os.geteuid() == 0 else 'no'}",
        f"Backend  : {backend.name}" + (f" ({getattr(backend, 'model', '')})" if hasattr(backend, "model") else ""),
        "",
        registry.capability_report(),
    ]
    mem_cap = registry.capability("get_memory_info")
    if mem_cap.level != "full":
        lines += ["", "Tip: for RAM slot and upgrade details run: sudo bash scripts/install-sudoers.sh"]
    return "\n".join(lines)


def _print_trace(reply: AgentReply) -> None:
    for inv in reply.invocations:
        tag = "cached" if inv.cached else f"{inv.duration_ms:.0f} ms"
        print(_style(f"  [tool] {inv.name} {inv.arguments or ''} ({tag}) <- {', '.join(inv.sources) or 'no sources'}", "2"))
    for note in reply.notes:
        print(_style(f"  [note] {note}", "2"))


def _show_audit(executor: Executor) -> None:
    if not executor.audit:
        print("Nothing has been executed yet.")
    for r in executor.audit:
        print(f"  {r.kind:4} {'ok ' if r.ok else 'ERR'} {r.target}" + (f"  ({r.detail})" if r.detail and r.detail != "ok" else ""))


def repl(agent: Agent, executor: Executor, registry: ToolRegistry, backend, verbose: bool) -> int:
    try:
        import readline  # noqa: F401  (line editing and history)
    except ImportError:
        pass
    print(f"hwassist {__version__}: ask about this machine's hardware. Type /help for commands.")
    reply = None
    while True:
        try:
            line = input(_style("you> ", "1")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in ("/quit", "/exit", "/q"):
            return 0
        if line == "/help":
            print(HELP)
        elif line == "/tools":
            print(registry.capability_report())
        elif line == "/audit":
            _show_audit(executor)
        elif line == "/doctor":
            print(doctor(registry, backend, executor))
        elif line == "/evidence":
            print(json.dumps(asdict(reply), indent=2) if reply else "Ask a question first.")
        elif line == "/refresh":
            agent.refresh()
            print("Cached readings cleared.")
        elif line == "/reset":
            reply = None
            agent.reset()
            print("Conversation cleared.")
        elif line.startswith("/"):
            print("Unknown command. Type /help.")
        else:
            try:
                reply = agent.ask(line)
            except LLMError as exc:
                print(f"Error: {exc}")
                continue
            print(f"\n{reply.text}\n")
            if verbose:
                _print_trace(reply)


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.json and (not args.question or args.doctor):
        print("--json requires -q without --doctor", file=sys.stderr)
        return 2
    if not sys.platform.startswith("linux"):
        print("hwassist inspects Linux systems only.", file=sys.stderr)
        return 2
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("Run hwassist as an ordinary user. Only the optional memory probe needs elevated access.", file=sys.stderr)
        return 2

    executor = Executor(allow_sudo=not args.no_sudo)
    registry = ToolRegistry(executor)
    registry.discover()
    try:
        backend = select_backend(args, say=lambda message: print(message, file=sys.stderr))
    except LLMError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.doctor:
        print(doctor(registry, backend, executor))
        return 0

    agent = Agent(backend, registry)
    if args.question:
        try:
            reply = agent.ask(args.question)
        except LLMError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(asdict(reply), indent=2))
            return 0
        print(reply.text)
        if args.verbose:
            _print_trace(reply)
        return 0
    return repl(agent, executor, registry, backend, args.verbose)
