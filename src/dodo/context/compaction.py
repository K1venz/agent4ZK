from __future__ import annotations

from dataclasses import dataclass

from dodo.core.types import CompressionArtifact, ConversationMessage, LoopState
from dodo.settings import Settings
from dodo.storage.object_store import FileObjectStore


@dataclass(slots=True)
class CompactionResult:
    messages: list[ConversationMessage]
    artifacts: list[CompressionArtifact]


class CompactionError(RuntimeError):
    """Raised when the compaction circuit breaker is open."""


class CompactionService:
    def __init__(self, settings: Settings, object_store: FileObjectStore) -> None:
        self.settings = settings
        self.object_store = object_store

    async def compact_if_needed(
        self,
        messages: list[ConversationMessage],
        state: LoopState,
        *,
        reactive: bool = False,
    ) -> CompactionResult:
        if state.compaction_failures >= self.settings.compact_failure_limit:
            raise CompactionError("compaction breaker is open")

        try:
            transformed = list(messages)
            artifacts: list[CompressionArtifact] = []

            transformed, snip_artifacts = self._snip(transformed)
            artifacts.extend(snip_artifacts)

            transformed, micro_artifacts = await self._microcompact(transformed)
            artifacts.extend(micro_artifacts)

            if len(transformed) > self.settings.collapse_trigger_messages:
                transformed, collapse_artifact = self._collapse_middle(transformed)
                artifacts.append(collapse_artifact)

            total_chars = sum(len(message.content) for message in transformed)
            if reactive or total_chars > self.settings.compact_trigger_chars:
                transformed, auto_artifact = self._autocompact(transformed, reactive=reactive)
                artifacts.append(auto_artifact)

            state.compaction_failures = 0
            return CompactionResult(messages=transformed, artifacts=artifacts)
        except Exception:
            state.compaction_failures += 1
            raise

    def _snip(
        self,
        messages: list[ConversationMessage],
    ) -> tuple[list[ConversationMessage], list[CompressionArtifact]]:
        artifacts: list[CompressionArtifact] = []
        updated: list[ConversationMessage] = []
        for message in messages:
            if message.role == "tool" and len(message.content.encode("utf-8")) > self.settings.snip_threshold_bytes:
                updated.append(
                    ConversationMessage(
                        role=message.role,
                        name=message.name,
                        content="[snip] tool output omitted; structure retained.",
                        metadata={**message.metadata, "snipped": True},
                    )
                )
                artifacts.append(
                    CompressionArtifact(
                        level="snip",
                        summary=f"Snipped tool output from {message.name or 'tool'}",
                        source_refs=[message.name or "tool"],
                        loss_level=1,
                    )
                )
            else:
                updated.append(message)
        return updated, artifacts

    async def _microcompact(
        self,
        messages: list[ConversationMessage],
    ) -> tuple[list[ConversationMessage], list[CompressionArtifact]]:
        artifacts: list[CompressionArtifact] = []
        updated: list[ConversationMessage] = []
        for message in messages:
            if message.role == "tool" and len(message.content.encode("utf-8")) > self.settings.microcompact_threshold_bytes:
                handle = await self.object_store.put_text("compaction", message.content)
                updated.append(
                    ConversationMessage(
                        role=message.role,
                        name=message.name,
                        content=f"[microcompact] tool output moved to object store handle={handle}",
                        metadata={**message.metadata, "offload_handle": handle},
                    )
                )
                artifacts.append(
                    CompressionArtifact(
                        level="microcompact",
                        summary=f"Offloaded large tool output for {message.name or 'tool'}",
                        source_refs=[message.name or "tool"],
                        recover_handle=handle,
                        loss_level=1,
                    )
                )
            else:
                updated.append(message)
        return updated, artifacts

    def _collapse_middle(
        self,
        messages: list[ConversationMessage],
    ) -> tuple[list[ConversationMessage], CompressionArtifact]:
        head = messages[:2]
        tail = messages[-4:]
        middle = messages[2:-4]
        summary_bits = [f"{message.role}: {message.content[:120]}" for message in middle]
        collapsed = ConversationMessage(
            role="system",
            content="[context collapse]\n" + "\n".join(summary_bits[:8]),
            metadata={"collapsed_count": len(middle)},
        )
        return (
            [*head, collapsed, *tail],
            CompressionArtifact(
                level="context_collapse",
                summary=f"Collapsed {len(middle)} middle messages",
                source_refs=[str(index) for index in range(len(middle))],
                loss_level=2,
            ),
        )

    def _autocompact(
        self,
        messages: list[ConversationMessage],
        *,
        reactive: bool,
    ) -> tuple[list[ConversationMessage], CompressionArtifact]:
        keep = messages[-6:]
        summary = "\n".join(
            f"{message.role}: {message.content[:160]}" for message in messages[:-6]
        )
        level = "reactive_compact" if reactive else "autocompact"
        compact_message = ConversationMessage(
            role="system",
            content=f"[{level}]\n{summary[:1500]}",
            metadata={"reactive": reactive},
        )
        return (
            [compact_message, *keep],
            CompressionArtifact(
                level="reactive_compact" if reactive else "autocompact",
                summary="Reactive compaction triggered after context overflow."
                if reactive
                else "Automatic compaction triggered by size threshold.",
                source_refs=[str(index) for index in range(max(0, len(messages) - 6))],
                loss_level=3 if reactive else 2,
            ),
        )

