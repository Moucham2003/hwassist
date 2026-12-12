"""End-to-end checks for the interview examples and trust boundaries."""
import json

import pytest

from hwassist import cli
from hwassist.agent import Agent
from hwassist.llm import LLMError, LLMResponse, RuleBasedBackend, ToolCall
from hwassist.llm.base import parse_message
from hwassist.llm.http import NoRedirect
from hwassist.registry import ToolRegistry
from .fakes import FakeExecutor, default_commands, default_files
from .test_agent import Scripted, make_agent


def test_ram_history_cannot_ground_gpu_answer():
    backend = Scripted([
        LLMResponse(tool_calls=[ToolCall("get_memory_info", {})]),
        LLMResponse(content='{"order":["get_memory_info"]}'),
        LLMResponse(content="RTX 9999"), LLMResponse(content="RTX 9999"),
    ])
    agent, _ = make_agent(backend)
    assert "16 GB" in agent.ask("RAM?").text
    reply = agent.ask("And what about the GPU?")
    assert "9999" not in reply.text and "verified system data" in reply.text
    assert not reply.evidence


def test_rejected_call_cannot_justify_prose():
    agent, ex = make_agent(Scripted([
        LLMResponse(tool_calls=[ToolCall("get_storage_info", {"device": "bad path"})]),
        LLMResponse(content="Yes, an NVMe drive is present."),
    ]))
    reply = agent.ask("Is my SSD NVMe?")
    assert "Invalid arguments" in reply.text and "Yes" not in reply.text
    assert "lsblk" not in ex.calls


def test_model_orders_whole_blocks():
    agent, _ = make_agent(Scripted([
        LLMResponse(tool_calls=[ToolCall("get_cpu_info", {}), ToolCall("get_gpu_info", {})]),
        LLMResponse(content='{"order":["get_gpu_info","get_cpu_info"]}'),
    ]))
    reply = agent.ask("Show my CPU and GPU")
    assert reply.text.index("RTX") < reply.text.index("cores")
    assert not reply.notes


def test_oversized_evidence_is_valid_json_and_rendered_locally():
    backend = Scripted([
        LLMResponse(tool_calls=[ToolCall("get_storage_info", {})]),
        LLMResponse(content="invented drive"),
    ])
    agent, _ = make_agent(backend, max_tool_chars=100)
    reply = agent.ask("Is my SSD NVMe?")
    assert json.loads(backend.seen[-1][-1]["content"])["ok"] is False
    assert "NVMe" in reply.text and "invented" not in reply.text


def test_session_refresh_and_reset():
    agent, _ = make_agent(RuleBasedBackend())
    agent.ask("RAM?")
    assert agent.ask("How much more can I add?").invocations[0].cached
    agent.refresh()
    assert not agent.ask("What about that?").invocations[0].cached
    agent.reset()
    assert not agent.ask("What about that?").invocations


def test_gpu_memory_and_free_slot_followups():
    agent, _ = make_agent(RuleBasedBackend())
    assert "4 GB VRAM" in agent.ask("How much video memory?").text
    assert "Free slots: 1" in agent.ask("How many RAM slots are free?").text
    assert "fits in" not in agent.ask("Can I add RAM?").text


def test_device_scope_does_not_leak_other_mounts():
    agent, _ = make_agent(RuleBasedBackend())
    reply = agent.ask("Free space on sda?")
    assert reply.evidence["get_storage_info"]["data"]["filesystems"] == []
    assert "264 GB" not in reply.text


@pytest.mark.parametrize("old,new", [
    ("Size: 16 GB", "Size: Unknown"),
    ("Number Of Devices: 2", "Number Of Devices: 4"),
    ("Maximum Capacity: 64 GB", "Maximum Capacity: 8 GB"),
])
def test_bad_firmware_never_becomes_purchase_advice(old, new):
    commands = default_commands()
    commands["dmidecode_memory"] = commands["dmidecode_memory"].replace(old, new)
    reg = ToolRegistry(FakeExecutor(commands=commands))
    reg.discover()
    reply = Agent(RuleBasedBackend(), reg).ask("Can I upgrade RAM?")
    assert "headroom" not in reply.text and "0 B installed" not in reply.text
    assert "max_supported_capacity" in reply.evidence["get_memory_info"]["unknown"]


def test_no_mixing_battery_measurement_units():
    files = default_files()
    del files["/sys/class/power_supply/BAT0/energy_full_design"]
    files["/sys/class/power_supply/BAT0/charge_full_design"] = "2500000"
    reg = ToolRegistry(FakeExecutor(files=files))
    reg.discover()
    assert reg.call("get_battery_info", {}).data["batteries"][0]["health_percent"] is None


@pytest.mark.parametrize("args", ["{", "[]", None, 1, ["bad"]])
def test_bad_model_arguments_fail_closed(args):
    with pytest.raises(LLMError):
        parse_message({"tool_calls": [{"function": {"name": "get_memory_info", "arguments": args}}]})


@pytest.mark.parametrize("args", [{"other": None}, {"include_empty_slots": "false"}, None])
def test_schema_is_strict(args):
    agent, _ = make_agent(RuleBasedBackend())
    assert not agent.registry.call("get_memory_info", args).ok


def test_discovery_guard_precedes_network(monkeypatch):
    monkeypatch.setattr(cli, "list_models", lambda host: pytest.fail("unexpected probe"))
    with pytest.raises(LLMError):
        cli.select_backend(cli.build_parser().parse_args(["--host","https://example.org"]))
    assert NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.org") is None


def test_cli_json_is_self_contained(monkeypatch, capsys):
    monkeypatch.setattr(cli.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.setattr(cli, "Executor", lambda **kw: FakeExecutor())
    assert cli.main(["--backend","rules","-q","RAM?","--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert "cmd:free -b" in document["invocations"][0]["sources"]
    assert document["evidence"]["get_memory_info"]["data"]["slots"]["free"] == 1
    assert "1A2B3C4D" not in json.dumps(document)


@pytest.mark.parametrize("kind", ["ollama", "openai"])
def test_local_model_protocol_round_trip(kind, monkeypatch):
    """Real loopback HTTP, simulated model. No installed weights or network service needed."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    from hwassist.llm import create_backend

    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, request))
            if len(seen) == 1:
                args = {} if kind == "ollama" else "{}"
                fn = {"name": "get_storage_info", "arguments": args}
                message = {"content": "", "tool_calls": [{"id": "disk1", "function": fn}]}
            else:
                message = {"content": '{"order":["get_storage_info"]}'}
            body = {"message": message}
            if kind == "openai":
                body = {"choices": [body]}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "")
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            agent, ex = make_agent(create_backend(kind, host=url))
            reply = agent.ask("Is my SSD NVMe?")
        finally:
            server.shutdown()
            thread.join()
    assert "Yes" in reply.text and reply.backend == kind and not reply.notes
    assert len(seen) == 2 and ex.calls.count("lsblk") == 1
    path, request = seen[-1]
    assert path == ("/api/chat" if kind == "ollama" else "/chat/completions")
    result = request["messages"][-1]
    assert result["role"] == "tool"
    assert json.loads(result["content"])["data"]["disks"][0]["kind"] == "NVMe SSD"


def test_unavailable_gpu_does_not_reuse_ram_context():
    commands = default_commands()
    del commands["lspci"], commands["nvidia_smi"]
    reg = ToolRegistry(FakeExecutor(commands=commands))
    reg.discover()
    agent = Agent(RuleBasedBackend(), reg)
    agent.ask("RAM?")
    assert "cannot read gpu" in agent.ask("And the GPU?").text
    assert "cannot read gpu" in agent.ask("What about that?").text
