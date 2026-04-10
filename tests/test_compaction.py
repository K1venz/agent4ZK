from __future__ import annotations

from pathlib import Path

import pytest

from dodo.context.compaction import CompactionError, CompactionService
from dodo.core.types import ConversationMessage, LoopState
from dodo.settings import Settings
from dodo.storage.object_store import FileObjectStore


@pytest.mark.asyncio
async def test_compaction_breaker_stops_after_limit(tmp_path: Path) -> None:
    settings = Settings(
        object_store_root=tmp_path / "object_store",
        memory_root=tmp_path / "memory",
        workspace_root=tmp_path / "workspace",
        compact_failure_limit=3,
    )
    service = CompactionService(settings, FileObjectStore(settings.object_store_root))
    state = LoopState(run_id="run_1", session_id="sess_1", compaction_failures=3)

    with pytest.raises(CompactionError):
        await service.compact_if_needed(
            [ConversationMessage(role="tool", content="hello")],
            state,
        )

