from __future__ import annotations

from pathlib import Path

import pytest

from dodo.core.types import LoopState, ToolCall
from dodo.editing.service import EditingService
from dodo.memory.service import MemoryService
from dodo.settings import Settings
from dodo.storage.object_store import FileObjectStore
from dodo.testing.service import TestService
from dodo.tools.base import ToolExecutionContext
from dodo.tools.builtin import build_builtin_tools
from dodo.tools.registry import ToolRegistry
from dodo.tools.scheduler import ToolScheduler


@pytest.mark.asyncio
async def test_scheduler_batches_reads_then_write(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.txt").write_text("alpha", encoding="utf-8")
    (workspace / "b.txt").write_text("beta", encoding="utf-8")

    settings = Settings(
        workspace_root=workspace,
        object_store_root=tmp_path / "object_store",
        memory_root=tmp_path / "memory",
    )
    registry = ToolRegistry()
    for tool in build_builtin_tools():
        registry.register(tool)
    scheduler = ToolScheduler(registry=registry, read_batch_limit=10)
    memory_service = MemoryService(settings)
    context = ToolExecutionContext(
        settings=settings,
        workspace_root=workspace,
        state=LoopState(run_id="run_1", session_id="sess_1"),
        memory_service=memory_service,
        registry=registry,
        object_store=FileObjectStore(settings.object_store_root),
        edit_service=EditingService(
            workspace_root=workspace,
            runtime_store=containerless_runtime_store(settings),
            object_store=FileObjectStore(settings.object_store_root),
        ),
        testing_service=TestService(
            workspace_root=workspace,
            runtime_store=containerless_runtime_store(settings),
            object_store=FileObjectStore(settings.object_store_root),
        ),
    )

    calls = [
        ToolCall(tool_name="read_file", arguments={"path": "a.txt", "_call_id": "tool_1"}),
        ToolCall(tool_name="read_file", arguments={"path": "b.txt", "_call_id": "tool_2"}),
        ToolCall(
            tool_name="write_file",
            arguments={"path": "c.txt", "content": "gamma", "_call_id": "tool_3"},
            base_context_version=0,
        ),
    ]
    batches = scheduler.build_batches(calls)
    result = await scheduler.execute(calls, context=context)

    assert len(batches) == 2
    assert batches[0].read_only is True
    assert batches[1].read_only is False
    assert len(result.observations) == 3
    assert result.write_calls == 1
    assert context.state.context_version == 1
    assert (workspace / "c.txt").read_text(encoding="utf-8") == "gamma"


def containerless_runtime_store(settings: Settings):
    from dodo.storage.repositories import build_runtime_store

    return build_runtime_store(settings)
