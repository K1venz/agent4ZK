from __future__ import annotations

import asyncio
from dataclasses import dataclass

from dodo.core.types import ContextModifier, ToolBatch, ToolCall, ToolObservation
from dodo.tools.base import ToolExecutionContext
from dodo.tools.registry import ToolRegistry


class ContextVersionConflict(RuntimeError):
    """Raised when a write tool planned against stale context tries to run."""


@dataclass(slots=True)
class BatchExecutionResult:
    observations: list[ToolObservation]
    applied_modifiers: list[ContextModifier]
    context_version: int
    write_calls: int


class ToolScheduler:
    def __init__(self, *, registry: ToolRegistry, read_batch_limit: int = 10) -> None:
        self.registry = registry
        self.read_batch_limit = read_batch_limit

    def build_batches(self, calls: list[ToolCall]) -> list[ToolBatch]:
        batches: list[ToolBatch] = []
        pending_reads: list[ToolCall] = []

        def flush_reads() -> None:
            nonlocal pending_reads
            if pending_reads:
                batches.append(ToolBatch(calls=pending_reads, read_only=True))
                pending_reads = []

        for call in calls:
            spec = self.registry.get(call.tool_name).spec
            if spec.is_read_only and spec.is_concurrency_safe:
                pending_reads.append(call)
                if len(pending_reads) >= self.read_batch_limit:
                    flush_reads()
                continue
            flush_reads()
            batches.append(ToolBatch(calls=[call], read_only=False))
        flush_reads()
        return batches

    async def execute(
        self,
        calls: list[ToolCall],
        *,
        context: ToolExecutionContext,
    ) -> BatchExecutionResult:
        observations: list[ToolObservation] = []
        applied_modifiers: list[ContextModifier] = []
        context_version = context.state.context_version
        write_calls = 0

        for batch in self.build_batches(calls):
            batch_observations: list[ToolObservation]
            if batch.read_only:
                coros = [
                    self.registry.get(call.tool_name).invoke(call.arguments, context)
                    for call in batch.calls
                ]
                batch_observations = list(await asyncio.gather(*coros))
            else:
                call = batch.calls[0]
                if call.base_context_version is not None and (
                    call.base_context_version != context.state.context_version
                ):
                    raise ContextVersionConflict(
                        f"stale write planned for context version "
                        f"{call.base_context_version}, current "
                        f"{context.state.context_version}"
                    )
                spec = self.registry.get(call.tool_name).spec
                if not spec.is_read_only:
                    write_calls += 1
                batch_observations = [
                    await self.registry.get(call.tool_name).invoke(
                        call.arguments,
                        context,
                    )
                ]

            observations.extend(batch_observations)
            for item in batch_observations:
                if item.context_modifier is not None:
                    applied_modifiers.append(item.context_modifier)
                    if item.context_modifier.writes_context:
                        context.state.context_version += 1
                        context_version = context.state.context_version

        return BatchExecutionResult(
            observations=observations,
            applied_modifiers=applied_modifiers,
            context_version=context_version,
            write_calls=write_calls,
        )
