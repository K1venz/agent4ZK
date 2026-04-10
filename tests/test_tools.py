from __future__ import annotations

from pathlib import Path

import pytest

from dodo.core.types import LoopState
from dodo.editing.service import EditingService
from dodo.memory.service import MemoryService
from dodo.settings import Settings
from dodo.storage.object_store import FileObjectStore
from dodo.storage.repositories import build_runtime_store
from dodo.testing.service import TestService
from dodo.tools.base import ToolExecutionContext, build_tool
from dodo.tools.builtin import build_builtin_tools
from dodo.tools.registry import ToolRegistry


@pytest.mark.asyncio
async def test_build_tool_defaults_are_fail_closed(tmp_path: Path) -> None:
    async def _handler(arguments, context):  # noqa: ANN001
        raise AssertionError("handler should not run")

    tool = build_tool(
        name="unsafe_default",
        description="Test tool",
        handler=_handler,
    )

    assert tool.spec.is_read_only is False
    assert tool.spec.is_concurrency_safe is False
    assert tool.spec.is_destructive is False
    assert tool.to_classifier_input({}) == ""


@pytest.mark.asyncio
async def test_tool_search_returns_full_contracts(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        object_store_root=tmp_path / "object_store",
        memory_root=tmp_path / "memory",
    )
    registry = ToolRegistry()
    for tool in build_builtin_tools():
        registry.register(tool)

    runtime_store = build_runtime_store(settings)
    object_store = FileObjectStore(settings.object_store_root)
    context = ToolExecutionContext(
        settings=settings,
        workspace_root=workspace,
        state=LoopState(run_id="run_1", session_id="sess_1"),
        memory_service=MemoryService(settings),
        registry=registry,
        object_store=object_store,
        edit_service=EditingService(
            workspace_root=workspace,
            runtime_store=runtime_store,
            object_store=object_store,
        ),
        testing_service=TestService(
            workspace_root=workspace,
            runtime_store=runtime_store,
            object_store=object_store,
        ),
    )

    observation = await registry.get("tool_search").invoke(
        {"query": "git commit", "_call_id": "tool_1"},
        context,
    )

    assert observation.success is True
    assert "name: git_commit" in observation.content
    assert "approval_required=" in observation.content
    assert "input_schema:" in observation.content
    assert observation.data["matched_tool_names"] == ["git_commit"]
