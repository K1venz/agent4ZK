from __future__ import annotations

import base64
from pathlib import Path

import pytest

from dodo.core.container import AppContainer
from dodo.core.types import UploadedFileRecord
from dodo.settings import Settings


TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+yF9kAAAAASUVORK5CYII="
)


@pytest.mark.asyncio
async def test_image_service_analyzes_uploaded_file(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'images.sqlite3'}",
    )
    container = AppContainer(settings)

    handle = await container.object_store.put_bytes("uploads", TINY_PNG, suffix=".png")
    record = UploadedFileRecord(
        session_id="sess_img",
        name="pixel.png",
        content_type="image/png",
        size=len(TINY_PNG),
        storage_handle=handle,
    )
    await container.runtime_store.save_file(record)

    analyzed = await container.image_service.analyze_file(file_id=record.file_id, mode="analyze")
    ocr = await container.image_service.analyze_file(file_id=record.file_id, mode="ocr")
    analyses = await container.image_service.list_analyses(record.file_id)

    assert analyzed.file_id == record.file_id
    assert analyzed.metadata["size_bytes"] == len(TINY_PNG)
    assert ocr.mode == "ocr"
    assert len(analyses) == 2
