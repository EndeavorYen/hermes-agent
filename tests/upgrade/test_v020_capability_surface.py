import importlib
from pathlib import Path


def test_v020_python_capabilities_are_importable_without_services():
    outbound = importlib.import_module("agent.outbound_webhooks")
    a2a = importlib.import_module("plugins.platforms.a2a")
    cli_commands = importlib.import_module("hermes_cli.cli_commands_mixin")
    command_registry = importlib.import_module("hermes_cli.commands")
    steering = importlib.import_module("agent.conversation_loop")
    compression = importlib.import_module("agent.conversation_compression")

    class PluginContext:
        def __init__(self):
            self.platforms = []

        def register_platform(self, **kwargs):
            self.platforms.append(kwargs)

    context = PluginContext()
    a2a.register(context)

    assert hasattr(outbound, "register_from_config")
    assert [platform["name"] for platform in context.platforms] == ["a2a"]
    assert hasattr(cli_commands.CLICommandsMixin, "_handle_voice_command")
    assert hasattr(cli_commands.CLICommandsMixin, "_handle_wake_command")
    assert "/blueprint" in command_registry.COMMANDS
    assert hasattr(steering, "_apply_active_turn_redirect")
    assert hasattr(compression, "recover_rotated_compression_session")


def test_v020_skill_and_sdk_descriptors_are_reachable():
    assert Path("skills/research/grounded-citations/SKILL.md").is_file()
    assert Path("apps/desktop/package.json").is_file()
    assert Path("web/src/plugins/sdk.d.ts").is_file()
