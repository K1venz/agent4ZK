from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from dodo.core.container import AppContainer
from dodo.core.model_gateway import SequenceModelGateway
from dodo.core.types import LoopState, ModelTurn, RunInput, RunMode, RunStatus, TokenUsage, ToolCall
from dodo.settings import Settings


async def wait_for_status(container: AppContainer, run_id: str, expected: str) -> None:
    for _ in range(50):
        run = await container.run_service.get_run(run_id)
        if run is not None and run.status.value == expected:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"run {run_id} did not reach status {expected}")


@pytest.mark.asyncio
async def test_run_service_completes_read_then_answer(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("hello dodo", encoding="utf-8")
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    gateway = SequenceModelGateway(
        [
            ModelTurn(
                action_type="tool_use",
                message="Need to inspect the notes first.",
                tool_calls=[ToolCall(tool_name="read_file", arguments={"path": "notes.txt"})],
            ),
            ModelTurn(
                action_type="final_answer",
                message="The note says hello dodo.",
            ),
        ]
    )
    container = AppContainer(settings, model_gateway=gateway)
    session = await container.run_service.create_session()

    result = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="What is in notes.txt?",
            mode=RunMode.AUTO,
        )
    )

    assert result.run.status.value == "running"
    await wait_for_status(container, result.run.run_id, "completed")
    completed_run = await container.run_service.get_run(result.run.run_id)
    assert completed_run is not None
    assert completed_run.final_output == "The note says hello dodo."
    metrics = await container.run_service.get_run_metrics(result.run.run_id)
    assert metrics is not None
    assert metrics.iterations >= 1
    assert metrics.input_tokens >= 0
    assert metrics.wall_clock_ms >= 0
    events = await container.run_service.list_events(result.run.run_id)
    assert any(event.event_type.value == "tool_completed" for event in events)
    assert any(event.event_type.value == "token_usage_updated" for event in events)
    assert any(event.event_type.value == "model_stream_delta" for event in events)


@pytest.mark.asyncio
async def test_run_metrics_estimate_cost_and_raise_budget_alerts(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        model_name="priced-model",
        model_pricing_json='{"priced-model":{"input_per_million":2.0,"output_per_million":4.0}}',
        budget_alert_cost_usd=0.002,
    )
    gateway = SequenceModelGateway(
        [
            ModelTurn(
                action_type="final_answer",
                message="done",
                token_usage=TokenUsage(input_tokens=1000, output_tokens=500),
            )
        ]
    )
    container = AppContainer(settings, model_gateway=gateway)
    session = await container.run_service.create_session()

    result = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="Trigger priced run.",
            mode=RunMode.AUTO,
        )
    )
    await wait_for_status(container, result.run.run_id, "completed")

    metrics = await container.run_service.get_run_metrics(result.run.run_id)
    assert metrics is not None
    assert metrics.estimated_cost_usd > 0
    assert metrics.budget_alert_triggered is True
    assert "cost_threshold" in metrics.budget_alerts


@pytest.mark.asyncio
async def test_run_service_waits_for_approval_then_resumes(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    gateway = SequenceModelGateway(
        [
            ModelTurn(
                action_type="tool_use",
                message="Need to run a command.",
                tool_calls=[ToolCall(tool_name="run_command", arguments={"command": "echo hi"})],
            ),
            ModelTurn(
                action_type="final_answer",
                message="Command executed.",
            ),
        ]
    )
    container = AppContainer(settings, model_gateway=gateway)
    session = await container.run_service.create_session()

    first = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="Run a shell command.",
            mode=RunMode.AUTO,
        )
    )
    await wait_for_status(container, first.run.run_id, "waiting_approval")
    paused_run = await container.run_service.get_run(first.run.run_id)
    assert paused_run is not None
    assert paused_run.status.value == "waiting_approval"

    resumed = await container.run_service.approve_run(first.run.run_id, approved=True)
    assert resumed.run.status.value == "running"
    await wait_for_status(container, first.run.run_id, "completed")
    completed_run = await container.run_service.get_run(first.run.run_id)
    assert completed_run is not None
    assert completed_run.final_output == "Command executed."


@pytest.mark.asyncio
async def test_run_service_rejects_thinking_blocks_without_budget(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    gateway = SequenceModelGateway(
        [
            ModelTurn(
                action_type="final_answer",
                message="This should fail.",
                thinking_blocks=[{"type": "thinking", "text": "hidden"}],
            )
        ]
    )
    container = AppContainer(settings, model_gateway=gateway)
    session = await container.run_service.create_session()

    result = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="Need deeper reasoning.",
            mode=RunMode.AUTO,
        )
    )

    await wait_for_status(container, result.run.run_id, "failed")
    failed_run = await container.run_service.get_run(result.run.run_id)
    assert failed_run is not None
    assert "max_thinking_length > 0" in (failed_run.error or "")


class OverflowOnceGateway:
    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, *, prompt, conversation, tool_specs, state):  # noqa: ANN001
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("prompt too long: maximum context length reached")
        return ModelTurn(
            action_type="final_answer",
            message="Recovered after reactive compact.",
        )


@pytest.mark.asyncio
async def test_run_service_recovers_from_context_overflow(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    container = AppContainer(settings, model_gateway=OverflowOnceGateway())
    session = await container.run_service.create_session()

    result = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="Summarize the current workspace state.",
            mode=RunMode.AUTO,
        )
    )

    await wait_for_status(container, result.run.run_id, "completed")
    completed_run = await container.run_service.get_run(result.run.run_id)
    assert completed_run is not None
    assert completed_run.final_output == "Recovered after reactive compact."
    events = await container.run_service.list_events(result.run.run_id)
    assert any(
        event.event_type.value == "compaction_applied"
        and event.payload.get("level") == "reactive_compact"
        for event in events
    )


class RecordingGateway:
    def __init__(self) -> None:
        self.conversations = []

    async def generate(self, *, prompt, conversation, tool_specs, state):  # noqa: ANN001
        self.conversations.append(list(conversation))
        return ModelTurn(
            action_type="final_answer",
            message=f"done-{len(self.conversations)}",
        )


class PromptRecordingGateway:
    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.calls = 0

    async def generate(self, *, prompt, conversation, tool_specs, state):  # noqa: ANN001
        self.prompts.append(prompt)
        self.calls += 1
        if self.calls == 1:
            return ModelTurn(
                action_type="tool_use",
                message="Need to inspect the notes first.",
                tool_calls=[ToolCall(tool_name="read_file", arguments={"path": "notes.txt"})],
            )
        return ModelTurn(
            action_type="final_answer",
            message="done",
        )


class ToolSearchPromptRecordingGateway:
    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.calls = 0

    async def generate(self, *, prompt, conversation, tool_specs, state):  # noqa: ANN001
        self.prompts.append(prompt)
        self.calls += 1
        if self.calls == 1:
            return ModelTurn(
                action_type="tool_use",
                message="I should inspect the tool contract first.",
                tool_calls=[ToolCall(tool_name="tool_search", arguments={"query": "read file"})],
            )
        return ModelTurn(
            action_type="final_answer",
            message="done",
        )


@pytest.mark.asyncio
async def test_new_run_replays_previous_session_history(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    gateway = RecordingGateway()
    container = AppContainer(settings, model_gateway=gateway)
    session = await container.run_service.create_session()

    first = await container.run_service.create_run(
        RunInput(session_id=session.session_id, input_text="first run", mode=RunMode.AUTO)
    )
    await wait_for_status(container, first.run.run_id, "completed")

    second = await container.run_service.create_run(
        RunInput(session_id=session.session_id, input_text="second run", mode=RunMode.AUTO)
    )
    await wait_for_status(container, second.run.run_id, "completed")

    second_conversation = gateway.conversations[-1]
    assert second_conversation[0].role == "system"
    assert "[session_replay]" in second_conversation[0].content
    assert "run_completed" in second_conversation[0].content


@pytest.mark.asyncio
async def test_selected_tool_contracts_are_injected_only_after_tool_selection(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("hello dodo", encoding="utf-8")
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    gateway = PromptRecordingGateway()
    container = AppContainer(settings, model_gateway=gateway)
    session = await container.run_service.create_session()

    result = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="Read notes.txt and summarize it.",
            mode=RunMode.AUTO,
        )
    )
    await wait_for_status(container, result.run.run_id, "completed")

    assert len(gateway.prompts) == 2
    first_prompt, second_prompt = gateway.prompts
    assert "Available tools (compact catalog):" in first_prompt
    assert "read_file: Read a workspace file." in first_prompt
    assert "Selected tool contracts for this assistant trajectory:" not in first_prompt
    assert "read_file: Read a text file from the workspace." not in first_prompt
    assert "Detailed tool contracts for this assistant trajectory:" in second_prompt
    assert "read_file: Read a text file from the workspace." in second_prompt


@pytest.mark.asyncio
async def test_tool_search_injects_detailed_contracts_on_next_round(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    gateway = ToolSearchPromptRecordingGateway()
    container = AppContainer(settings, model_gateway=gateway)
    session = await container.run_service.create_session()

    result = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="Find the right tool for reading a file.",
            mode=RunMode.AUTO,
        )
    )
    await wait_for_status(container, result.run.run_id, "completed")

    assert len(gateway.prompts) == 2
    first_prompt, second_prompt = gateway.prompts
    assert "read_file: Read a workspace file." in first_prompt
    assert "Detailed tool contracts for this assistant trajectory:" not in first_prompt
    assert "Detailed tool contracts for this assistant trajectory:" in second_prompt
    assert "read_file: Read a text file from the workspace." in second_prompt


@pytest.mark.asyncio
async def test_large_tool_result_is_offloaded_and_reloadable(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    large_content = "alpha\n" * 2000
    (workspace / "large.txt").write_text(large_content, encoding="utf-8")
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        tool_result_persist_threshold_chars=200,
        tool_result_preview_chars=40,
    )
    gateway = SequenceModelGateway(
        [
            ModelTurn(
                action_type="tool_use",
                message="Read the large file.",
                tool_calls=[ToolCall(tool_name="read_file", arguments={"path": "large.txt"})],
            ),
            ModelTurn(action_type="final_answer", message="done"),
        ]
    )
    container = AppContainer(settings, model_gateway=gateway)
    session = await container.run_service.create_session()

    result = await container.run_service.create_run(
        RunInput(session_id=session.session_id, input_text="read large file", mode=RunMode.AUTO)
    )
    await wait_for_status(container, result.run.run_id, "completed")

    events = await container.run_service.list_events(result.run.run_id)
    tool_event = next(event for event in events if event.event_type.value == "tool_completed")
    offload_key = tool_event.payload["offload_key"]
    assert offload_key is not None
    assert 'load_offloaded_result(handle="' in tool_event.payload["content"]
    assert await container.object_store.get_text(offload_key) == large_content

    observation = await container.registry.get("load_offloaded_result").invoke(
        {"handle": offload_key, "offset": 0, "max_chars": 20, "_call_id": "tool_reload"},
        container.tool_context(
            state=LoopState(
                run_id="run_local",
                session_id=session.session_id,
                status=RunStatus.RUNNING,
            )
        ),
    )
    assert "alpha" in observation.content


@pytest.mark.asyncio
async def test_plan_run_generates_artifact_and_execute_plan_creates_auto_run(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'plan-run.sqlite3'}",
    )
    gateway = SequenceModelGateway(
        [
            ModelTurn(
                action_type="final_answer",
                message="1. Inspect current state\n2. Apply the requested update\n3. Verify the result",
            ),
            ModelTurn(
                action_type="final_answer",
                message="Plan executed successfully.",
            ),
        ]
    )
    container = AppContainer(settings, model_gateway=gateway)
    session = await container.run_service.create_session()

    planned = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="Plan the requested update.",
            mode=RunMode.PLAN,
        )
    )
    await wait_for_status(container, planned.run.run_id, "completed")

    plan = await container.run_service.get_plan(planned.run.run_id)
    assert plan is not None
    assert len(plan.steps) == 3
    assert plan.status.value == "draft"

    executed = await container.run_service.execute_plan(planned.run.run_id, operator="user")
    await wait_for_status(container, executed.run.run_id, "completed")
    executed_run = await container.run_service.get_run(executed.run.run_id)
    updated_plan = await container.run_service.get_plan(planned.run.run_id)
    events = await container.run_service.list_events(planned.run.run_id)

    assert executed_run is not None
    assert executed_run.final_output == "Plan executed successfully."
    assert executed_run.metadata["plan_run_id"] == planned.run.run_id
    assert updated_plan is not None
    assert updated_plan.status.value == "executed"
    assert updated_plan.executed_run_id == executed.run.run_id
    assert any(event.event_type.value == "plan_generated" for event in events)
    assert any(event.event_type.value == "plan_executed" for event in events)
