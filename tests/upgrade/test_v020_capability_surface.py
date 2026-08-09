import importlib
from pathlib import Path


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

GROUNDED_CITATIONS_DESCRIPTORS = {
    Path("skills/research/grounded-citations/SKILL.md"),
    Path("skills/research/grounded-citations/scripts/sources.py"),
    Path("skills/research/grounded-citations/references/citation-formats.md"),
    Path("skills/research/grounded-citations/references/grounding-rationale.md"),
}

DESKTOP_PLUGIN_SDK_DESCRIPTORS = {
    Path("apps/desktop/package.json"),
    Path("apps/desktop/src/sdk/index.ts"),
    Path("apps/desktop/src/contrib/plugin.ts"),
    Path("apps/desktop/src/contrib/runtime-loader.ts"),
    Path("website/docs/developer-guide/desktop-plugin-sdk.md"),
}


def test_v020_a2a_v1_and_signed_webhook_apis_are_registered():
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

    assert callable(outbound.register_from_config)
    assert "secret" in outbound.WebhookTarget.__dataclass_fields__
    assert callable(outbound._build_delivery)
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


def test_v020_redirect_and_recovery_seams_are_reachable():
    steering = importlib.import_module("agent.conversation_loop")
    compression = importlib.import_module("agent.conversation_compression")

    assert callable(steering._apply_active_turn_redirect)
    assert callable(steering._get_continuation_prompt)
    assert callable(compression.recover_rotated_compression_session)


def test_v020_grounding_and_desktop_sdk_descriptors_are_reachable():
    assert all(path.is_file() for path in GROUNDED_CITATIONS_DESCRIPTORS)
    assert all(path.is_file() for path in DESKTOP_PLUGIN_SDK_DESCRIPTORS)
