from __future__ import annotations

import pytest

from dodo.core.types import RunMode, ToolCall, ToolSpec
from dodo.safety.gateway import SafetyGateway
from dodo.settings import Settings


@pytest.mark.asyncio
async def test_bash_rules_deny_rm_rf() -> None:
    gateway = SafetyGateway(Settings())
    decision, _ = await gateway.evaluate(
        run_id="run_1",
        mode=RunMode.YOLO,
        prompt_hash="abc",
        tool_call=ToolCall(tool_name="run_command", arguments={"command": "rm -rf /tmp/x"}),
        spec=ToolSpec(name="run_command", description="shell"),
    )

    assert decision.decision.value == "deny"
    assert decision.source == "bash_rules"


@pytest.mark.asyncio
async def test_bash_rules_deny_unicode_whitespace() -> None:
    gateway = SafetyGateway(Settings())
    command = "echo\u200b hello"
    decision, _ = await gateway.evaluate(
        run_id="run_1",
        mode=RunMode.YOLO,
        prompt_hash="abc",
        tool_call=ToolCall(tool_name="run_command", arguments={"command": command}),
        spec=ToolSpec(name="run_command", description="shell"),
    )

    assert decision.decision.value == "deny"


@pytest.mark.asyncio
async def test_bash_rules_deny_command_substitution() -> None:
    gateway = SafetyGateway(Settings())
    decision, _ = await gateway.evaluate(
        run_id="run_1",
        mode=RunMode.YOLO,
        prompt_hash="abc",
        tool_call=ToolCall(tool_name="run_command", arguments={"command": "echo $(whoami)"}),
        spec=ToolSpec(name="run_command", description="shell"),
    )

    assert decision.decision.value == "deny"
    assert decision.source == "bash_rules"


@pytest.mark.asyncio
async def test_bash_rules_ask_for_shell_indirection() -> None:
    gateway = SafetyGateway(Settings())
    decision, _ = await gateway.evaluate(
        run_id="run_1",
        mode=RunMode.YOLO,
        prompt_hash="abc",
        tool_call=ToolCall(tool_name="run_command", arguments={"command": "source ./env.sh && echo ready"}),
        spec=ToolSpec(name="run_command", description="shell"),
    )

    assert decision.decision.value == "ask_user"


@pytest.mark.asyncio
async def test_config_rules_deny_git_push() -> None:
    gateway = SafetyGateway(Settings(git_allow_push=False))
    decision, _ = await gateway.evaluate(
        run_id="run_1",
        mode=RunMode.YOLO,
        prompt_hash="abc",
        tool_call=ToolCall(tool_name="run_command", arguments={"command": "git push origin main"}),
        spec=ToolSpec(name="run_command", description="shell"),
    )

    assert decision.decision.value == "deny"
    assert decision.source == "config_rules"
