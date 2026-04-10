from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from dodo.core.container import AppContainer
from dodo.core.types import OrchestrationInput, OrchestrationStatus
from dodo.settings import Settings


class ProfileAwareGateway:
    async def generate(self, *, prompt, conversation, tool_specs, state):  # noqa: ANN001
        user_message = conversation[-1].content if conversation else ""
        if "Profile: planner" in user_message:
            return _final_answer("Plan ready: inspect, implement, validate.")
        if "Profile: coder" in user_message:
            return _final_answer("Code changes applied safely.")
        if "Profile: reviewer" in user_message:
            return _final_answer("Review complete: no critical issues found.")
        return _final_answer("Sub-task completed.")


class SlowPlannerGateway:
    async def generate(self, *, prompt, conversation, tool_specs, state):  # noqa: ANN001
        user_message = conversation[-1].content if conversation else ""
        if "Profile: planner" in user_message:
            await asyncio.sleep(0.2)
            return _final_answer("Plan ready after slow analysis.")
        return _final_answer("Finished.")


def _final_answer(message: str):
    from dodo.core.types import ModelTurn

    return ModelTurn(action_type="final_answer", message=message)


async def _wait_for_orchestration_status(
    container: AppContainer,
    orchestration_id: str,
    expected: str,
) -> None:
    for _ in range(100):
        payload = await container.orchestration_service.get_orchestration(orchestration_id)
        if payload is not None and payload.orchestration.status.value == expected:
            return
        await asyncio.sleep(0.03)
    raise AssertionError(
        f"orchestration {orchestration_id} did not reach status {expected}"
    )


@pytest.mark.asyncio
async def test_orchestration_service_completes_default_dag(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'orch.sqlite3'}",
    )
    container = AppContainer(settings, model_gateway=ProfileAwareGateway())
    session = await container.run_service.create_session(metadata={"title": "orch"})

    result = await container.orchestration_service.create_orchestration(
        OrchestrationInput(
            session_id=session.session_id,
            input_text="Implement the next safe improvement.",
        )
    )

    await _wait_for_orchestration_status(
        container,
        result.orchestration.orchestration_id,
        OrchestrationStatus.COMPLETED.value,
    )
    completed = await container.orchestration_service.get_orchestration(
        result.orchestration.orchestration_id
    )
    assert completed is not None
    assert completed.orchestration.status == OrchestrationStatus.COMPLETED
    assert len(completed.tasks) == 3
    assert all(task.run_id for task in completed.tasks)
    assert "Implementation (coder)" in completed.orchestration.final_output
    events = await container.orchestration_service.list_events(
        result.orchestration.orchestration_id
    )
    assert any(event.event_type.value == "task_started" for event in events)
    assert any(event.event_type.value == "orchestration_completed" for event in events)


@pytest.mark.asyncio
async def test_orchestration_cancel_marks_pending_tasks(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'orch-cancel.sqlite3'}",
    )
    container = AppContainer(settings, model_gateway=SlowPlannerGateway())
    session = await container.run_service.create_session(metadata={"title": "orch-cancel"})

    result = await container.orchestration_service.create_orchestration(
        OrchestrationInput(
            session_id=session.session_id,
            input_text="Plan and then execute.",
        )
    )

    await asyncio.sleep(0.05)
    canceled = await container.orchestration_service.cancel_orchestration(
        result.orchestration.orchestration_id
    )
    assert canceled.orchestration.status == OrchestrationStatus.CANCELED
    assert any(task.status.value == "canceled" for task in canceled.tasks)
