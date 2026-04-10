from __future__ import annotations

from pathlib import Path

import pytest

from dodo.core.container import AppContainer
from dodo.editing.service import EditPreviewInput
from dodo.settings import Settings


@pytest.mark.asyncio
async def test_editing_service_preview_commit_and_rollback(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "notes.txt"
    target.write_text("alpha\nbeta\n", encoding="utf-8")
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'edits.sqlite3'}",
    )
    container = AppContainer(settings)

    preview = await container.edit_service.preview_edit(
        EditPreviewInput(
            path="notes.txt",
            reason="replace beta",
            old_text="beta",
            new_text="gamma",
        )
    )

    assert preview.status.value == "previewed"
    assert "-beta" in preview.diff_text
    assert "+gamma" in preview.diff_text
    assert target.read_text(encoding="utf-8") == "alpha\nbeta\n"

    committed = await container.edit_service.commit_edit(preview.edit_id)
    assert committed.status.value == "committed"
    assert target.read_text(encoding="utf-8") == "alpha\ngamma\n"

    rolled_back = await container.edit_service.rollback_edit(preview.edit_id)
    assert rolled_back.status.value == "rolled_back"
    assert target.read_text(encoding="utf-8") == "alpha\nbeta\n"
