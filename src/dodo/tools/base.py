from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from dodo.core.types import LoopState, ToolObservation, ToolSpec
from dodo.memory.service import MemoryService
from dodo.settings import Settings
from dodo.storage.object_store import FileObjectStore

if TYPE_CHECKING:
    from dodo.auth.service import AuthService
    from dodo.editing.service import EditingService
    from dodo.image.service import ImageService
    from dodo.search.service import SearchService
    from dodo.testing.service import TestService
    from dodo.tools.registry import ToolRegistry


@dataclass(slots=True)
class ToolExecutionContext:
    settings: Settings
    workspace_root: Path
    state: LoopState
    memory_service: MemoryService
    registry: "ToolRegistry"
    object_store: FileObjectStore
    edit_service: "EditingService"
    testing_service: "TestService"
    image_service: "ImageService | None" = None
    search_service: "SearchService | None" = None
    auth_service: "AuthService | None" = None


ToolHandler = Callable[[dict[str, Any], ToolExecutionContext], Awaitable[ToolObservation]]
ToolClassifierInputBuilder = Callable[[dict[str, Any]], str]


@dataclass(slots=True)
class Tool:
    spec: ToolSpec
    handler: ToolHandler
    classifier_input_builder: ToolClassifierInputBuilder = field(default=lambda _arguments: "")

    async def invoke(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolObservation:
        return await self.handler(arguments, context)

    def to_classifier_input(self, arguments: dict[str, Any]) -> str:
        value = self.classifier_input_builder(arguments)
        return value if isinstance(value, str) else ""


def build_tool(
    *,
    name: str,
    description: str,
    compact_description: str | None = None,
    handler: ToolHandler,
    input_schema: dict[str, Any] | None = None,
    is_read_only: bool = False,
    is_concurrency_safe: bool = False,
    is_destructive: bool = False,
    side_effect_level: str = "high",
    resource_scope: str = "global",
    timeout_seconds: int = 30,
    requires_approval: bool = False,
    max_result_chars: int = 20_000,
    catalog_group: str = "base",
    classifier_input_builder: ToolClassifierInputBuilder | None = None,
) -> Tool:
    return Tool(
        spec=ToolSpec(
            name=name,
            description=description,
            compact_description=(compact_description or description).strip(),
            input_schema=input_schema or {},
            is_read_only=is_read_only,
            is_concurrency_safe=is_concurrency_safe,
            is_destructive=is_destructive,
            side_effect_level=side_effect_level,
            resource_scope=resource_scope,
            timeout_seconds=timeout_seconds,
            requires_approval=requires_approval,
            max_result_chars=max_result_chars,
            catalog_group=catalog_group,
        ),
        handler=handler,
        classifier_input_builder=classifier_input_builder or (lambda _arguments: ""),
    )
