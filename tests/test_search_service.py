from __future__ import annotations

from pathlib import Path

import pytest

from dodo.core.container import AppContainer
from dodo.settings import Settings


@pytest.mark.asyncio
async def test_search_service_returns_workspace_hits(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "README.md").write_text("Dodo orchestration planner and coder agent\n", encoding="utf-8")
    (workspace / "notes.txt").write_text("secondary file\n", encoding="utf-8")

    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    container = AppContainer(settings)

    hits = await container.search_service.search("planner agent", limit=5, include_history=False)

    assert hits
    assert any(item.path == "README.md" for item in hits)
    assert any(item.source in {"workspace", "semantic"} for item in hits)
