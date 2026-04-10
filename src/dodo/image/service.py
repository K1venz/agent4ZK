from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

from dodo.core.types import ImageAnalysisRecord
from dodo.storage.object_store import FileObjectStore
from dodo.storage.repositories import RuntimeStore


class ImageServiceError(RuntimeError):
    pass


class ImageService:
    def __init__(
        self,
        *,
        runtime_store: RuntimeStore,
        object_store: FileObjectStore,
    ) -> None:
        self.runtime_store = runtime_store
        self.object_store = object_store

    async def analyze_file(
        self,
        *,
        file_id: str,
        session_id: str | None = None,
        mode: str = "analyze",
    ) -> ImageAnalysisRecord:
        file_record = await self.runtime_store.get_file(file_id)
        if file_record is None:
            raise ImageServiceError(f"Unknown file_id: {file_id}")
        path = self.object_store.path_for(file_record.storage_handle)
        metadata = self._inspect_image(path)
        summary = (
            f"{file_record.name}: {metadata.get('format', 'unknown')} "
            f"{metadata.get('width', '?')}x{metadata.get('height', '?')}"
        )
        text: str | None = None
        if mode == "ocr":
            text = await self._ocr_image(path)
            summary = f"{summary} | OCR {'available' if text else 'not available'}"
        record = ImageAnalysisRecord(
            file_id=file_id,
            session_id=session_id or file_record.session_id,
            mode=mode,
            summary=summary,
            text=text,
            metadata=metadata,
        )
        await self.runtime_store.save_image_analysis(record)
        return record

    async def list_analyses(self, file_id: str) -> list[ImageAnalysisRecord]:
        return await self.runtime_store.list_image_analyses(file_id)

    def _inspect_image(self, path: Path) -> dict[str, Any]:
        try:
            from PIL import Image
        except Exception:
            return {
                "path": str(path),
                "format": path.suffix.lstrip(".").lower() or "unknown",
                "size_bytes": path.stat().st_size,
            }

        with Image.open(path) as image:
            return {
                "path": str(path),
                "format": image.format,
                "mode": image.mode,
                "width": image.width,
                "height": image.height,
                "size_bytes": path.stat().st_size,
            }

    async def _ocr_image(self, path: Path) -> str | None:
        tesseract = shutil.which("tesseract")
        if not tesseract:
            return None
        process = await asyncio.create_subprocess_exec(
            tesseract,
            str(path),
            "stdout",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _stderr = await process.communicate()
        if process.returncode != 0:
            return None
        text = stdout.decode("utf-8", errors="ignore").strip()
        return text or None
