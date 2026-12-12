import json

from hwassist.agent import Agent, unverified_numbers
from hwassist.llm.base import LLMBackend, LLMError, LLMResponse, ToolCall
from hwassist.llm.ollama import to_wire as ollama_wire
from hwassist.llm import RuleBasedBackend, create_backend, is_loopback
from hwassist.registry import ToolRegistry
from .fakes import FakeExecutor, fixture
import pytest


class Scripted(LLMBackend):
    name = "scripted"

    def __init__(self, steps):
        self.steps, self.seen = list(steps), []

    def chat(self, messages, tools):
        self.seen.append(messages)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def make_agent(backend, **kw):
    ex = FakeExecutor()
    reg = ToolRegistry(ex)
    reg.discover()
    return Agent(backend, reg, **kw), ex


def test_tool_loop_and_grounded_answer():
    backend = Scripted([
        LLMResponse(tool_calls=[ToolCall("get_memory_info", {}, "c1")]),
        LLMResponse(content="You have 16 GB in 1 of 2 slots; the board supports up to 64 GB, so add up to 32 GB."),
    ])
    agent, _ = make_agent(backend)
    reply = agent.ask("Can I add more RAM?")
    assert "16 GB" in reply.text and "unverified" not in reply.text
    assert [i.name for i in reply.invocations] == ["get_memory_info"]
    tool_msg = [m for m in backend.seen[1] if m["role"] == "tool"][0]
    assert json.loads(tool_msg["content"])["data"]["slots"]["free"] == 1


def test_results_are_cached_within_ttl():
    backend = Scripted([
        LLMResponse(tool_calls=[ToolCall("get_cpu_info", {}, "a")]), LLMResponse(content="ok"),
        LLMResponse(tool_calls=[ToolCall("get_cpu_info", {}, "b")]), LLMResponse(content="ok"),
    ])
    agent, ex = make_agent(backend)
    agent.ask("cpu?")
    second = agent.ask("cpu again?")
    assert second.invocations[0].cached is True
    assert ex.calls.count("lscpu") == 1  # discovery does not run lscpu; only one real run


def test_answer_without_tool_is_nudged_then_refused():
    backend = Scripted([
        LLMResponse(content="You have 32 GB of RAM."),
        LLMResponse(content="Definitely 32 GB."),
    ])
    agent, _ = make_agent(backend)
    reply = agent.ask("How much RAM do I have?")
    assert "32 GB" not in reply.text and "verified system data" in reply.text


def test_nudge_recovers_when_model_then_calls_tool():
    backend = Scripted([
        LLMResponse(content="Probably 8 GB."),
        LLMResponse(tool_calls=[ToolCall("get_memory_info", {}, "x")]),
        LLMResponse(content="You have 16 GB installed."),
    ])
    agent, _ = make_agent(backend)
    assert "16 GB" in agent.ask("How much RAM do I have?").text


def test_invented_numbers_are_excluded():
    backend = Scripted([
        LLMResponse(tool_calls=[ToolCall("get_memory_info", {}, "c")]),
        LLMResponse(content="You have 16 GB at 4800 MT/s."),
    ])
    reply = make_agent(backend)[0].ask("RAM?")
    assert "4800" not in reply.text and "16 GB" in reply.text
    assert any("unverified" in note for note in reply.notes)


def test_unverified_numbers_helper_tolerances():
    ev = '{"max_ghz":4.7,"speed":"3200 MT/s","size":"16 GB"}'
    assert unverified_numbers("up to 4.7 GHz, 3.2 GHz memory, 16 GB", ev) == []
    assert unverified_numbers("it has 64 GB", ev) == ["64"]


def test_llm_failure_falls_back_to_deterministic_mode():
    backend = Scripted([LLMError("cannot reach model server")])
    reply = make_agent(backend)[0].ask("How many CPU cores do I have?")
    assert "12 cores" in reply.text and reply.backend == "rules"
    assert any("unavailable" in n for n in reply.notes)


def test_bad_tool_arguments_are_returned_to_the_model_not_executed():
    backend = Scripted([
        LLMResponse(tool_calls=[ToolCall("get_storage_info", {"device": "sda; reboot"}, "z")]),
        LLMResponse(content="I could not look that up."),
    ])
    agent, ex = make_agent(backend)
    reply = agent.ask("disk sda?")
    assert reply.invocations[0].ok is False and "lsblk" not in ex.calls


def test_rules_backend_follow_up_reuses_context():
    agent, _ = make_agent(RuleBasedBackend())
    first = agent.ask("How much RAM do I have?")
    assert "16 GB" in first.text
    second = agent.ask("and what about the GPU?")
    assert [i.name for i in second.invocations] == ["get_gpu_info"]
    third = agent.ask("what about that?")  # pronoun: repeats the previous topic
    assert [i.name for i in third.invocations] == ["get_gpu_info"]


def test_rules_spec_example_answers():
    agent, _ = make_agent(RuleBasedBackend())
    text = agent.ask("Can I add more RAM, and how much?").text
    assert "16 GB" in text and "1 of 2 slots" in text and "64 GB" in text and "32 GB" in text
    assert "Yes" in agent.ask("Is my SSD NVMe?").text


def test_history_is_trimmed():
    agent, _ = make_agent(RuleBasedBackend(), max_history_turns=2)
    for q in ("cpu?", "ram?", "gpu?", "battery?"):
        agent.ask(q)
    assert len(agent._history) == 2


def test_privacy_guard_blocks_remote_hosts():
    assert is_loopback("http://127.0.0.1:11434") and is_loopback("http://localhost:8080/v1")
    assert not is_loopback("https://api.example.com/v1")
    with pytest.raises(LLMError):
        create_backend("openai", host="https://api.example.com/v1")
    assert create_backend("openai", host="https://api.example.com/v1", allow_remote=True)


def test_ollama_wire_format():
    wire = ollama_wire([
        {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "name": "get_cpu_info", "arguments": {}}]},
        {"role": "tool", "name": "get_cpu_info", "tool_call_id": "1", "content": "{}"},
    ])
    assert wire[0]["tool_calls"][0]["function"]["name"] == "get_cpu_info"
    assert wire[1] == {"role": "tool", "tool_name": "get_cpu_info", "content": "{}"}


def test_unavailable_component_gets_an_explanation_not_a_refusal():
    ex = FakeExecutor(commands={"lscpu": "", "free": fixture("free.txt")}, files={})
    reg = ToolRegistry(ex)
    reg.discover()
    reply = Agent(RuleBasedBackend(), reg).ask("show me my battery")
    assert "cannot read battery" in reply.text and "verified" not in reply.text


def test_command_requests_get_a_read_only_answer():
    agent, ex = make_agent(RuleBasedBackend())
    before = list(ex.calls)  # discovery probes dmidecode once
    assert "read-only" in agent.ask("sudo rm -rf /").text
    assert ex.calls == before
