from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from dodo.core.container import AppContainer
from dodo.core.model_gateway import SequenceModelGateway
from dodo.core.types import ModelTurn, RunInput, RunMode
from dodo.editing.service import EditPreviewInput
from dodo.settings import Settings


async def wait_for_status(container: AppContainer, run_id: str, expected: str) -> None:
    for _ in range(50):
        run = await container.run_service.get_run(run_id)
        if run is not None and run.status.value == expected:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"run {run_id} did not reach status {expected}")


@pytest.mark.asyncio
async def test_sqlite_runtime_store_persists_session_run_and_events(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    database_path = tmp_path / "dodo.sqlite3"
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{database_path}",
    )
    gateway = SequenceModelGateway(
        [
            ModelTurn(
                action_type="final_answer",
                message="SQLite-backed runtime store works.",
            )
        ]
    )
    container = AppContainer(settings, model_gateway=gateway)

    session = await container.run_service.create_session(metadata={"title": "sqlite-test"})
    result = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="Verify sqlite persistence.",
            mode=RunMode.AUTO,
        )
    )
    await wait_for_status(container, result.run.run_id, "completed")

    stored_session = await container.runtime_store.get_session(session.session_id)
    assert stored_session is not None
    assert stored_session.metadata["title"] == "sqlite-test"

    stored_run = await container.run_service.get_run(result.run.run_id)
    assert stored_run is not None
    assert stored_run.final_output == "SQLite-backed runtime store works."

    events = await container.run_service.list_events(result.run.run_id)
    assert any(event.event_type.value == "run_created" for event in events)
    assert any(event.event_type.value == "run_completed" for event in events)
    assert database_path.exists()


@pytest.mark.asyncio
async def test_hybrid_runtime_store_persists_and_remains_readable(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    database_path = tmp_path / "dodo-hybrid.sqlite3"
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="hybrid",
        database_url=f"sqlite+aiosqlite:///{database_path}",
    )
    gateway = SequenceModelGateway(
        [
            ModelTurn(
                action_type="final_answer",
                message="Hybrid-backed runtime store works.",
            )
        ]
    )
    container = AppContainer(settings, model_gateway=gateway)

    session = await container.run_service.create_session(metadata={"title": "hybrid-test"})
    result = await container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text="Verify hybrid persistence.",
            mode=RunMode.AUTO,
        )
    )
    await wait_for_status(container, result.run.run_id, "completed")

    stored_run = await container.run_service.get_run(result.run.run_id)
    assert stored_run is not None
    assert stored_run.final_output == "Hybrid-backed runtime store works."

    events = await container.run_service.list_events(result.run.run_id)
    assert any(event.event_type.value == "run_created" for event in events)
    assert any(event.event_type.value == "run_completed" for event in events)


@pytest.mark.asyncio
async def test_sqlite_runtime_store_persists_edit_records(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "example.txt").write_text("one\n", encoding="utf-8")
    database_path = tmp_path / "dodo-edits.sqlite3"
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{database_path}",
    )
    container = AppContainer(settings)

    preview = await container.edit_service.preview_edit(
        EditPreviewInput(path="example.txt", old_text="one", new_text="two")
    )
    loaded = await container.runtime_store.get_edit(preview.edit_id)

    assert loaded is not None
    assert loaded.edit_id == preview.edit_id
    assert loaded.path == "example.txt"
    assert loaded.status.value == "previewed"
