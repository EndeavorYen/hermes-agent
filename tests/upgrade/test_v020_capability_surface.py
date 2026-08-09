import importlib
import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch


REPO_ROOT = Path(__file__).resolve().parents[2]

V020_POWER_COMMANDS = {
    "approvals",
    "battery",
    "blueprint",
    "context",
    "diff",
    "egress",
    "focus",
    "init",
}


def _tool_definitions(*names: str) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": f"{name} tool",
                "parameters": {"type": "object", "properties": {}},
            },
        }
        for name in names
    ]


def _assistant_message(content="", tool_calls=None):
    return SimpleNamespace(content=content, tool_calls=tool_calls)


def _response(content="", finish_reason="stop", tool_calls=None):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=_assistant_message(content, tool_calls),
                finish_reason=finish_reason,
            )
        ],
        model="test/model",
        usage=None,
    )


def _tool_call(name="web_search", call_id="call_v020"):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments="{}"),
    )


def _conversation_agent() -> Any:
    from run_agent import AIAgent

    with (
        patch(
            "run_agent.get_tool_definitions",
            return_value=_tool_definitions("web_search"),
        ),
        patch("run_agent.check_toolset_requirements", return_value={}),
        patch("run_agent.OpenAI"),
    ):
        agent = AIAgent(
            api_key="test-key-1234567890",
            base_url="https://example.com/v1",
            model="test/model",
            quiet_mode=True,
            skip_context_files=True,
            skip_memory=True,
        )
    agent.client = MagicMock()
    setattr(agent, "_cached_system_prompt", "You are helpful.")
    setattr(agent, "_use_prompt_caching", False)
    setattr(agent, "compression_enabled", False)
    setattr(agent, "save_trajectories", False)
    return agent


def _typescript_interface_fields(source: str, name: str) -> set[str]:
    match = re.search(
        rf"^export interface {re.escape(name)}\s*\{{(.*?)^\}}",
        source,
        flags=re.MULTILINE | re.DOTALL,
    )
    if not match:
        return set()
    return set(
        re.findall(
            r"^\s{2}(?:readonly\s+)?([A-Za-z_$][\w$]*)\??\s*:",
            match.group(1),
            re.MULTILINE,
        )
    )


def test_v020_a2a_v1_and_signed_webhook_request_are_operational(monkeypatch):
    outbound = importlib.import_module("agent.outbound_webhooks")
    a2a = importlib.import_module("plugins.platforms.a2a")
    a2a_protocol = importlib.import_module("plugins.platforms.a2a.protocol")

    class PluginContext:
        def __init__(self):
            self.platforms = []
            self.tools = []

        def register_platform(self, **kwargs):
            self.platforms.append(kwargs)

        def register_tool(self, **kwargs):
            self.tools.append(kwargs)

    context = PluginContext()
    a2a.register(context)

    body = (
        b'{"hook_event_name":"on_session_end",'
        b'"timestamp":"2026-08-10T00:00:00Z"}'
    )
    changed_body = body.replace(b"00:00:00Z", b"00:00:01Z")
    target = outbound.WebhookTarget(
        url="https://hooks.example.test/hermes",
        events=["on_session_end"],
        secret="v020-secret",
        timeout=7,
    )

    delivery = outbound._build_delivery(
        "on_session_end", target, body, "delivery-v020"
    )
    changed_delivery = outbound._build_delivery(
        "on_session_end", target, changed_body, "delivery-v020"
    )

    class Response:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class Opener:
        def __init__(self):
            self.request = None
            self.timeout = None

        def open(self, request, timeout):
            self.request = request
            self.timeout = timeout
            return Response()

    opener = Opener()
    monkeypatch.setattr(outbound, "_opener", opener)
    outbound._deliver(delivery)

    assert opener.request is not None
    request_headers = {
        key.lower(): value for key, value in opener.request.header_items()
    }
    assert opener.request.full_url == "https://hooks.example.test/hermes"
    assert opener.request.get_method() == "POST"
    assert opener.request.data == body
    assert opener.timeout == 7
    assert request_headers["x-hermes-event"] == "on_session_end"
    assert request_headers["x-hermes-delivery"] == "delivery-v020"
    assert request_headers["x-hermes-signature-256"] == (
        "sha256=2aea880aecb38f4e5ce73cb126f60cb3bb44170f0971f9906d4838fc7eaefe19"
    )
    assert changed_delivery["headers"]["X-Hermes-Signature-256"] == (
        "sha256=54975bf5288ce9eedaca0d432bcfa3363c15631c1848834b1189e5e339ec15e3"
    )
    assert (
        changed_delivery["headers"]["X-Hermes-Signature-256"]
        != delivery["headers"]["X-Hermes-Signature-256"]
    )
    assert a2a_protocol.PROTOCOL_VERSION == "1.0"
    assert [platform["name"] for platform in context.platforms] == ["a2a"]
    assert {tool["name"] for tool in context.tools} == {
        "a2a_call",
        "a2a_discover",
        "a2a_history",
        "a2a_list",
        "a2a_orchestrate",
    }


def test_v020_voice_wake_and_power_commands_are_registered():
    cli_commands = importlib.import_module("hermes_cli.cli_commands_mixin")
    command_registry = importlib.import_module("hermes_cli.commands")

    voice = command_registry.resolve_command("voice")
    wake = command_registry.resolve_command("wake")

    assert voice is not None and voice.name == "voice"
    assert wake is not None and wake.name == "wake"
    assert hasattr(cli_commands.CLICommandsMixin, "_handle_voice_command")
    assert hasattr(cli_commands.CLICommandsMixin, "_handle_wake_command")
    assert {
        name
        for name in V020_POWER_COMMANDS
        if command_registry.resolve_command(name) is not None
    } == V020_POWER_COMMANDS


def test_v020_active_redirect_preserves_provider_and_transcript_state():
    steering = importlib.import_module("agent.conversation_loop")
    agent = SimpleNamespace(
        _current_streamed_assistant_text="<think>private</think>Visible draft.",
        _strip_think_blocks=lambda text: re.sub(
            r"<think>.*?</think>", "", text, flags=re.DOTALL
        ),
        _stream_needs_break=False,
    )
    messages = [
        {"role": "user", "content": "Start with SQLite."},
        {"role": "assistant", "content": "Already committed."},
    ]

    steering._apply_active_turn_redirect(agent, messages, "Use Postgres instead.")

    assert [message["role"] for message in messages] == [
        "user",
        "assistant",
        "user",
    ]
    assert messages[-1]["content"] == "Use Postgres instead."
    assert "Visible draft." in messages[-1]["api_content"]
    assert "private" not in messages[-1]["api_content"]
    assert "interrupted assistant response" in messages[-1]["api_content"]
    assert agent._current_streamed_assistant_text == ""
    assert agent._stream_needs_break is True


def test_v020_rotated_compression_recovers_durable_child(tmp_path):
    compression = importlib.import_module("agent.conversation_compression")
    from hermes_state import SessionDB

    db = SessionDB(db_path=tmp_path / "state.db")
    parent_id = "v020-parent"
    child_id = "v020-child"
    db.create_session(parent_id, source="cli")
    db.end_session(parent_id, "compression")
    db.create_session(
        child_id,
        source="cli",
        parent_session_id=parent_id,
        system_prompt="compacted system",
    )
    db.append_message(child_id, "user", "[CONTEXT COMPACTION] durable summary")
    db.append_message(child_id, "assistant", "Recovered child tail.")

    lifecycle = []

    class Compressor:
        def on_session_start(self, session_id, **kwargs):
            lifecycle.append((session_id, kwargs))

    class MemoryManager:
        def __init__(self):
            self.switches = []

        def on_session_switch(self, session_id, **kwargs):
            self.switches.append((session_id, kwargs))

    memory = MemoryManager()
    agent = SimpleNamespace(
        _session_db=db,
        session_id=parent_id,
        context_compressor=Compressor(),
        _memory_manager=memory,
        platform="cli",
        _gateway_session_key=None,
        _cached_system_prompt="old system",
    )

    try:
        recovered = compression.recover_rotated_compression_session(agent)
    finally:
        db.close()

    assert recovered is not None
    assert [message["content"] for message in recovered] == [
        "[CONTEXT COMPACTION] durable summary",
        "Recovered child tail.",
    ]
    assert agent.session_id == child_id
    assert agent._cached_system_prompt == "compacted system"
    assert agent._last_flushed_db_idx == 2
    assert lifecycle[0][0] == child_id
    assert lifecycle[0][1]["boundary_reason"] == "compression"
    assert lifecycle[0][1]["old_session_id"] == parent_id
    assert memory.switches == [
        (
            child_id,
            {
                "parent_session_id": parent_id,
                "reset": False,
                "reason": "compression",
            },
        )
    ]


def test_v020_dropped_tool_call_recovers_with_valid_message_sequence(monkeypatch):
    loop = importlib.import_module("agent.conversation_loop")
    agent = _conversation_agent()
    agent.client.chat.completions.create.side_effect = [
        _response("I will search.", finish_reason="tool_calls", tool_calls=[]),
        _response(
            "",
            finish_reason="tool_calls",
            tool_calls=[_tool_call()],
        ),
        _response("Recovered after the tool result."),
    ]

    monkeypatch.setattr(loop, "jittered_backoff", lambda *_args, **_kwargs: 0.0)
    with (
        patch("run_agent.handle_function_call", return_value="search result"),
        patch.object(agent, "_persist_session"),
        patch.object(agent, "_save_trajectory"),
        patch.object(agent, "_cleanup_task_resources"),
    ):
        result = agent.run_conversation("Find the answer.")

    assert agent.client.chat.completions.create.call_count == 3
    second_request = agent.client.chat.completions.create.call_args_list[1].kwargs[
        "messages"
    ]
    assert [message["role"] for message in second_request[-2:]] == [
        "assistant",
        "user",
    ]
    assert "actual tool call now" in second_request[-1]["content"]
    assert [message["role"] for message in result["messages"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert result["completed"] is True
    assert result["final_response"] == "Recovered after the tool result."


def test_v020_post_tool_empty_response_recovers_with_valid_alternation(monkeypatch):
    loop = importlib.import_module("agent.conversation_loop")
    agent = _conversation_agent()
    agent.client.chat.completions.create.side_effect = [
        _response(
            "",
            finish_reason="tool_calls",
            tool_calls=[_tool_call()],
        ),
        _response(""),
        _response("Recovered from the empty response."),
    ]

    monkeypatch.setattr(loop, "jittered_backoff", lambda *_args, **_kwargs: 0.0)
    with (
        patch("run_agent.handle_function_call", return_value="search result"),
        patch.object(agent, "_persist_session"),
        patch.object(agent, "_save_trajectory"),
        patch.object(agent, "_cleanup_task_resources"),
    ):
        result = agent.run_conversation("Use a tool, then answer.")

    assert agent.client.chat.completions.create.call_count == 3
    third_request = agent.client.chat.completions.create.call_args_list[2].kwargs[
        "messages"
    ]
    assert [message["role"] for message in third_request[-3:]] == [
        "tool",
        "assistant",
        "user",
    ]
    assert third_request[-2]["content"] == "(empty)"
    assert "process the tool results" in third_request[-1]["content"]
    assert [message["role"] for message in result["messages"]] == [
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert result["completed"] is True
    assert result["final_response"] == "Recovered from the empty response."


def test_v020_grounded_citations_loads_and_enforces_source_contract(
    monkeypatch, tmp_path
):
    from tools import skills_tool

    monkeypatch.setattr(skills_tool, "SKILLS_DIR", REPO_ROOT / "skills")
    skills_tool._SKILLS_CACHE.clear()

    loaded = json.loads(
        skills_tool.skill_view("grounded-citations", preprocess=False)
    )

    assert loaded["success"] is True
    assert loaded["name"] == "grounded-citations"
    assert loaded["description"] == (
        "Ground answers and documents in cited, verifiable sources."
    )
    assert loaded["metadata"]["hermes"]["category"] == "research"
    assert {"Grounding", "Sources"} <= set(loaded["metadata"]["hermes"]["tags"])
    assert loaded["linked_files"] == {
        "references": [
            "references/citation-formats.md",
            "references/grounding-rationale.md",
        ],
        "scripts": ["scripts/sources.py", "scripts/_hermes_home.py"],
    }
    assert "Register every source at retrieval time" in loaded["content"]
    assert "verify --evidence" in loaded["content"]

    script = Path(loaded["skill_dir"]) / "scripts" / "sources.py"
    spec = importlib.util.spec_from_file_location("v020_grounded_sources", script)
    assert spec is not None and spec.loader is not None
    sources = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sources)

    ledger = tmp_path / "ledger.json"
    registered = sources.add_sources(
        ledger, ["https://example.test/source#fragment"], title="Verified source"
    )
    assert registered == [
        {
            "id": 1,
            "url": "https://example.test/source",
            "title": "Verified source",
            "accessed": registered[0]["accessed"],
        }
    ]
    draft = tmp_path / "draft.md"
    draft.write_text(
        "A claim backed by the registered source.[1]\n\n"
        "Sources:\n[1] https://example.test/source\n",
        encoding="utf-8",
    )
    code, errors, _stats = sources.verify_draft(
        draft, sources.load_ledger(ledger)["sources"]
    )
    assert (code, errors) == (0, [])


def test_v020_native_desktop_sdk_resolves_exported_plugin_contract():
    package = json.loads((REPO_ROOT / "apps/desktop/package.json").read_text())
    tsconfig = json.loads((REPO_ROOT / "apps/desktop/tsconfig.json").read_text())

    assert package["productName"] == "Hermes"
    assert package["private"] is True
    assert package["type"] == "module"
    assert package["description"] == "Native desktop shell for Hermes Agent."
    assert "tsc -p . --noEmit" in package["scripts"]["typecheck"]

    alias = tsconfig["compilerOptions"]["paths"]["@hermes/plugin-sdk"]
    assert alias == ["./src/sdk/index.ts"]
    sdk_module = (REPO_ROOT / "apps/desktop" / alias[0]).resolve()
    assert sdk_module == (REPO_ROOT / "apps/desktop/src/sdk/index.ts").resolve()

    sdk_source = sdk_module.read_text(encoding="utf-8")
    plugin_source = (REPO_ROOT / "apps/desktop/src/contrib/plugin.ts").read_text(
        encoding="utf-8"
    )

    assert re.search(
        r"export type\s*\{[^}]*\bHermesPlugin\b[^}]*\bPluginContext\b[^}]*\}"
        r"\s*from '@/contrib/plugin'",
        sdk_source,
        flags=re.DOTALL,
    )
    assert _typescript_interface_fields(plugin_source, "HermesPlugin") == {
        "id",
        "name",
        "defaultEnabled",
        "register",
    }
    assert _typescript_interface_fields(plugin_source, "PluginContext") == {
        "source",
        "register",
        "registerMany",
        "onDispose",
        "rest",
        "socket",
        "storage",
        "i18n",
    }
    assert "export const host =" in sdk_source
    assert "export const PANES_AREA = 'panes'" in sdk_source
    assert "export const STATUSBAR_AREAS =" in sdk_source
    assert "export { triggerHaptic as haptic }" in sdk_source
    assert "KEYBINDS_AREA" in sdk_source
