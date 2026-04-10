from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path

from dodo.core.types import EditOperationRecord, EditStatus
from dodo.storage.object_store import FileObjectStore
from dodo.storage.repositories import RuntimeStore


class EditOperationError(RuntimeError):
    """Raised when an edit request cannot be processed."""


class EditNotFoundError(EditOperationError):
    """Raised when an edit id cannot be located."""


class EditConflictError(EditOperationError):
    """Raised when an edit is committed against changed content."""


@dataclass(slots=True)
class EditPreviewInput:
    path: str
    reason: str | None = None
    session_id: str | None = None
    run_id: str | None = None
    old_text: str | None = None
    new_text: str | None = None
    content: str | None = None
    replace_all: bool = False
    append: bool = False


class EditingService:
    def __init__(
        self,
        *,
        workspace_root: Path,
        runtime_store: RuntimeStore,
        object_store: FileObjectStore,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.runtime_store = runtime_store
        self.object_store = object_store

    async def preview_edit(self, input_data: EditPreviewInput) -> EditOperationRecord:
        path = self._resolve_path(input_data.path)
        original_exists = path.exists()
        original_content = path.read_text(encoding="utf-8") if original_exists else ""
        updated_content, strategy = self._apply_preview(original_content, input_data)
        diff_text = self._build_diff(
            relative_path=str(path.relative_to(self.workspace_root)),
            original=original_content,
            updated=updated_content,
        )

        record = EditOperationRecord(
            session_id=input_data.session_id,
            run_id=input_data.run_id,
            path=str(path.relative_to(self.workspace_root)),
            reason=input_data.reason,
            status=EditStatus.PREVIEWED,
            diff_text=diff_text or "[no changes]",
            original_handle="pending",
            preview_handle="pending",
            metadata={
                "original_exists": original_exists,
                "strategy": strategy,
                "original_hash": self._content_hash(original_content),
                "preview_hash": self._content_hash(updated_content),
                "is_noop": original_content == updated_content,
            },
        )
        record.original_handle = await self.object_store.put_text(
            "edit_snapshots",
            original_content,
            key=f"{record.edit_id}_original",
        )
        record.preview_handle = await self.object_store.put_text(
            "edit_previews",
            updated_content,
            key=f"{record.edit_id}_preview",
        )
        await self.runtime_store.save_edit(record)
        return record

    async def commit_edit(self, edit_id: str) -> EditOperationRecord:
        record = await self._get_edit(edit_id)
        if record.status == EditStatus.COMMITTED:
            return record
        path = self._resolve_path(record.path)
        current_content = path.read_text(encoding="utf-8") if path.exists() else ""
        current_hash = self._content_hash(current_content)
        if current_hash != str(record.metadata.get("original_hash", "")):
            raise EditConflictError(
                f"File {record.path} changed since preview. Refresh the preview before committing."
            )
        preview_content = await self.object_store.get_text(record.preview_handle)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(preview_content, encoding="utf-8")
        record.status = EditStatus.COMMITTED
        record.updated_at = datetime.now(tz=UTC)
        record.metadata["committed_at"] = record.updated_at.isoformat()
        record.metadata["committed_hash"] = self._content_hash(preview_content)
        await self.runtime_store.save_edit(record)
        return record

    async def rollback_edit(self, edit_id: str) -> EditOperationRecord:
        record = await self._get_edit(edit_id)
        if record.status != EditStatus.COMMITTED:
            raise EditOperationError(f"Edit {edit_id} is not committed and cannot be rolled back.")
        path = self._resolve_path(record.path)
        original_content = await self.object_store.get_text(record.original_handle)
        if bool(record.metadata.get("original_exists", False)):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(original_content, encoding="utf-8")
        elif path.exists():
            path.unlink()
        record.status = EditStatus.ROLLED_BACK
        record.updated_at = datetime.now(tz=UTC)
        record.metadata["rolled_back_at"] = record.updated_at.isoformat()
        await self.runtime_store.save_edit(record)
        return record

    async def get_edit(self, edit_id: str) -> EditOperationRecord | None:
        return await self.runtime_store.get_edit(edit_id)

    async def _get_edit(self, edit_id: str) -> EditOperationRecord:
        record = await self.runtime_store.get_edit(edit_id)
        if record is None:
            raise EditNotFoundError(f"Unknown edit_id: {edit_id}")
        return record

    def _resolve_path(self, value: str) -> Path:
        candidate = (self.workspace_root / value).resolve()
        if not candidate.is_relative_to(self.workspace_root):
            raise EditOperationError(f"Path escapes workspace: {value}")
        return candidate

    def _apply_preview(self, original_content: str, input_data: EditPreviewInput) -> tuple[str, str]:
        if input_data.content is not None:
            return input_data.content, "replace_content"
        new_text = input_data.new_text or ""
        if input_data.append:
            return original_content + new_text, "append"
        old_text = input_data.old_text or ""
        if old_text:
            if old_text not in original_content:
                raise EditOperationError("Target text for replacement was not found in the file.")
            return original_content.replace(old_text, new_text, 1), "replace_once"
        if input_data.replace_all:
            return new_text, "replace_all"
        if not original_content and new_text:
            return new_text, "create_file"
        raise EditOperationError(
            "An edit preview requires one of: content, old_text/new_text, append, or replace_all."
        )

    def _build_diff(self, *, relative_path: str, original: str, updated: str) -> str:
        diff = unified_diff(
            original.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=relative_path,
            tofile=relative_path,
            lineterm="",
        )
        return "\n".join(diff)

    def _content_hash(self, content: str) -> str:
        return sha256(content.encode("utf-8")).hexdigest()
