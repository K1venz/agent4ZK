from __future__ import annotations

import time
from datetime import UTC, datetime
from hashlib import sha256

from dodo.context.compaction import CompactionError, CompactionService
from dodo.core.model_gateway import ModelGateway
from dodo.core.prompts import build_prompt_segments, compile_prompt, stable_hash
from dodo.core.types import (
    CacheSource,
    ConversationMessage,
    Decision,
    EventRecord,
    EventType,
    LoopBudget,
    LoopState,
    ModelTurn,
    RunCheckpoint,
    RunMode,
    RunMetricsRecord,
    RunOutput,
    RunRecord,
    RunStatus,
    ToolCall,
    ToolObservation,
)
from dodo.memory.service import MemoryService
from dodo.metrics.service import MetricsService
from dodo.plan.service import PlanService
from dodo.safety.gateway import SafetyGateway
from dodo.settings import Settings
from dodo.storage.cache import AsyncCache
from dodo.storage.repositories import RuntimeStore
from dodo.tools.base import ToolExecutionContext
from dodo.tools.registry import ToolRegistry
from dodo.tools.scheduler import ContextVersionConflict, ToolScheduler


class QueryLoop:
    def __init__(
        self,
        *,
        settings: Settings,
        runtime_store: RuntimeStore,
        cache: AsyncCache,
        model_gateway: ModelGateway,
        registry: ToolRegistry,
        scheduler: ToolScheduler,
        memory_service: MemoryService,
        compaction_service: CompactionService,
        safety_gateway: SafetyGateway,
        plan_service: PlanService,
        metrics_service: MetricsService,
        tool_context_factory,
    ) -> None:
        self.settings = settings
        self.runtime_store = runtime_store
        self.cache = cache
        self.model_gateway = model_gateway
        self.registry = registry
        self.scheduler = scheduler
        self.memory_service = memory_service
        self.compaction_service = compaction_service
        self.safety_gateway = safety_gateway
        self.plan_service = plan_service
        self.metrics_service = metrics_service
        self.tool_context_factory = tool_context_factory

    async def run(
        self,
        run: RunRecord,
        *,
        checkpoint: RunCheckpoint | None = None,
    ) -> RunOutput:
        if checkpoint is not None:
            messages = checkpoint.messages
        else:
            messages = []
            session_replay = await self.memory_service.load_session_replay(
                run.session_id,
                exclude_run_id=run.run_id,
            )
            if session_replay:
                messages.append(
                    ConversationMessage(
                        role="system",
                        content=session_replay,
                        metadata={"session_replay": True},
                    )
                )
            messages.append(ConversationMessage(role="user", content=run.input_text))
        state = checkpoint.state if checkpoint is not None else LoopState(
            run_id=run.run_id,
            session_id=run.session_id,
            status=RunStatus.RUNNING,
        )
        pending_tool_calls = checkpoint.pending_tool_calls if checkpoint is not None else []
        last_prompt_hash = checkpoint.last_prompt_hash if checkpoint is not None else None
        approval_override = checkpoint is not None and bool(checkpoint.pending_tool_calls)
        recent_observations = self._recent_observations_from_messages(messages)
        budget = LoopBudget(
            max_loops=self.settings.max_loops,
            max_tool_calls=self.settings.max_tool_calls,
            max_write_calls=self.settings.max_write_calls,
            token_budget=self.settings.token_budget,
            wall_clock_budget_seconds=self.settings.wall_clock_budget_seconds,
        )
        started = time.monotonic()
        metrics = {
            "prompt_cache_hits": 0,
            "prompt_cache_misses": 0,
            "tool_contract_cache_writes": 0,
            "model_latency_ms": 0,
            "tool_latency_ms": 0,
            "compaction_count": 0,
            "memory_pointer_count": 0,
            "budget_exhausted": False,
        }

        run.status = RunStatus.RUNNING
        run.updated_at = datetime.now(tz=UTC)
        run.context_version = state.context_version
        await self.runtime_store.save_run(run)
        try:
            while True:
                self._enforce_budget(state, budget=budget, started=started)

                if pending_tool_calls:
                    last_prompt_hash = last_prompt_hash or stable_hash(run.input_text)
                    outcome = await self._execute_tool_calls(
                        run=run,
                        state=state,
                        messages=messages,
                        tool_calls=pending_tool_calls,
                        prompt_hash=last_prompt_hash,
                        approval_override=approval_override,
                        recent_observations=recent_observations,
                        metrics=metrics,
                    )
                    if outcome is not None:
                        return outcome
                    pending_tool_calls = []
                    approval_override = False
                    continue

                state.iteration += 1
                await self._emit(
                    run=run,
                    event_type=EventType.LOOP_STARTED,
                    payload={"iteration": state.iteration},
                )

                memory_pointers = await self.memory_service.assemble_memory_pointers(
                    run.input_text,
                    recent_tool_names={item.tool_name for item in recent_observations},
                )
                metrics["memory_pointer_count"] = len(memory_pointers)
                try:
                    compaction = await self.compaction_service.compact_if_needed(messages, state)
                    messages = compaction.messages
                    metrics["compaction_count"] += len(compaction.artifacts)
                    for artifact in compaction.artifacts:
                        await self._emit(
                            run=run,
                            event_type=EventType.COMPACTION_APPLIED,
                            payload=artifact.model_dump(mode="json"),
                        )
                except CompactionError:
                    run.status = RunStatus.FAILED
                    run.error = "Compaction breaker opened after repeated failures."
                    await self.runtime_store.save_run(run)
                    await self._emit(
                        run=run,
                        event_type=EventType.RUN_FAILED,
                        payload={"error": run.error},
                    )
                    return RunOutput(run=run, state=state)

                prompt_hash, prompt = await self._build_prompt(
                    state=state,
                    messages=messages,
                    memory_pointers=memory_pointers,
                    recent_observations=recent_observations,
                    metrics=metrics,
                )
                last_prompt_hash = prompt_hash
                try:
                    model_started = time.perf_counter()
                    turn = await self.model_gateway.generate(
                        prompt=prompt,
                        conversation=messages,
                        tool_specs=self.registry.list_specs(),
                        state=state,
                    )
                    metrics["model_latency_ms"] += int((time.perf_counter() - model_started) * 1000)
                except Exception as exc:
                    if not self._is_context_overflow_error(exc):
                        raise
                    reactive = await self.compaction_service.compact_if_needed(
                        messages,
                        state,
                        reactive=True,
                    )
                    messages = reactive.messages
                    metrics["compaction_count"] += len(reactive.artifacts)
                    for artifact in reactive.artifacts:
                        await self._emit(
                            run=run,
                            event_type=EventType.COMPACTION_APPLIED,
                            payload=artifact.model_dump(mode="json"),
                        )
                    prompt_hash, prompt = await self._build_prompt(
                        state=state,
                        messages=messages,
                        memory_pointers=memory_pointers,
                        recent_observations=recent_observations,
                        metrics=metrics,
                    )
                    last_prompt_hash = prompt_hash
                    model_started = time.perf_counter()
                    turn = await self.model_gateway.generate(
                        prompt=prompt,
                        conversation=messages,
                        tool_specs=self.registry.list_specs(),
                        state=state,
                    )
                    metrics["model_latency_ms"] += int((time.perf_counter() - model_started) * 1000)
                state.token_usage.input_tokens += turn.token_usage.input_tokens
                state.token_usage.output_tokens += turn.token_usage.output_tokens
                state.token_usage.cached_tokens += turn.token_usage.cached_tokens
                self._validate_thinking_blocks(run=run, turn=turn)
                await self._emit(
                    run=run,
                    event_type=EventType.TOKEN_USAGE_UPDATED,
                    payload={
                        "iteration": state.iteration,
                        "last_turn": turn.token_usage.model_dump(mode="json"),
                        "cumulative": state.token_usage.model_dump(mode="json"),
                    },
                )
                if turn.message and turn.action_type != "tool_use":
                    await self._emit_streaming_message(
                        run=run,
                        message=turn.message,
                        action_type=turn.action_type,
                        token_usage=state.token_usage.model_dump(mode="json"),
                    )
                await self._emit(
                    run=run,
                    event_type=EventType.MODEL_COMPLETED,
                    payload=turn.model_dump(mode="json"),
                )

                if turn.message:
                    messages.append(
                        ConversationMessage(
                            role="assistant",
                            content=turn.message,
                            metadata={
                                "action_type": turn.action_type,
                                "thinking_blocks": turn.thinking_blocks,
                                "selected_tool_names": [call.tool_name for call in turn.tool_calls],
                            },
                        )
                    )

                outcome = await self._handle_turn(
                    run=run,
                    state=state,
                    messages=messages,
                    turn=turn,
                    prompt_hash=prompt_hash,
                    recent_observations=recent_observations,
                    metrics=metrics,
                )
                if outcome is not None:
                    return outcome
        except RuntimeError as exc:
            if "budget" in str(exc).lower():
                metrics["budget_exhausted"] = True
            raise
        finally:
            await self._persist_metrics(
                run=run,
                state=state,
                started=started,
                metrics=metrics,
            )

    async def _handle_turn(
        self,
        *,
        run: RunRecord,
        state: LoopState,
        messages: list[ConversationMessage],
        turn: ModelTurn,
        prompt_hash: str,
        recent_observations: list[ToolObservation],
        metrics: dict[str, int | bool],
    ) -> RunOutput | None:
        if turn.action_type == "final_answer":
            output = (turn.message or "").strip() or "Model finished without textual output."
            return await self._finalize(
                run=run,
                state=state,
                status=RunStatus.COMPLETED,
                output=output,
            )
        if turn.action_type == "request_clarification":
            state.pending_clarification = turn.message or "User clarification required."
            return await self._finalize(
                run=run,
                state=state,
                status=RunStatus.COMPLETED,
                output=state.pending_clarification,
            )
        if turn.action_type == "abort":
            return await self._finalize(
                run=run,
                state=state,
                status=RunStatus.ABORTED,
                output=turn.message or "Run aborted by model.",
            )
        if turn.action_type != "tool_use":
            return await self._finalize(
                run=run,
                state=state,
                status=RunStatus.FAILED,
                output="Invalid model action type.",
            )
        self._remember_detailed_tools(
            state=state,
            tool_names=[call.tool_name for call in turn.tool_calls],
        )
        return await self._execute_tool_calls(
            run=run,
            state=state,
            messages=messages,
            tool_calls=turn.tool_calls,
            prompt_hash=prompt_hash,
            approval_override=False,
            recent_observations=recent_observations,
            metrics=metrics,
        )

    async def _execute_tool_calls(
        self,
        *,
        run: RunRecord,
        state: LoopState,
        messages: list[ConversationMessage],
        tool_calls: list[ToolCall],
        prompt_hash: str,
        approval_override: bool,
        recent_observations: list[ToolObservation],
        metrics: dict[str, int | bool],
    ) -> RunOutput | None:
        prepared_calls: list[ToolCall] = []
        for call in tool_calls:
            prepared_calls.append(
                ToolCall(
                    call_id=call.call_id,
                    tool_name=call.tool_name,
                    base_context_version=call.base_context_version,
                    arguments={**call.arguments, "_call_id": call.call_id},
                )
            )

        for call in prepared_calls:
            tool = self.registry.get(call.tool_name)
            spec = tool.spec
            decision, audit = await self.safety_gateway.evaluate(
                run_id=run.run_id,
                mode=run.mode,
                prompt_hash=prompt_hash,
                tool_call=call,
                spec=spec,
                classifier_input=tool.to_classifier_input(call.arguments),
            )
            await self.runtime_store.append_audit(audit)
            await self._emit(
                run=run,
                event_type=EventType.SAFETY_DECISION,
                payload={
                    "tool_name": call.tool_name,
                    "decision": decision.decision.value,
                    "reason": decision.reason,
                    "source": decision.source,
                },
            )
            if decision.decision == Decision.DENY:
                return await self._finalize(
                    run=run,
                    state=state,
                    status=RunStatus.ABORTED,
                    output=f"Tool denied: {call.tool_name}. {decision.reason}",
                )
            if decision.decision == Decision.ASK_USER:
                if approval_override:
                    continue
                checkpoint = RunCheckpoint(
                    state=state,
                    messages=messages,
                    pending_tool_calls=prepared_calls,
                    last_prompt_hash=prompt_hash,
                )
                await self.runtime_store.save_checkpoint(run.run_id, checkpoint)
                state.status = RunStatus.WAITING_APPROVAL
                run.status = RunStatus.WAITING_APPROVAL
                run.context_version = state.context_version
                run.updated_at = datetime.now(tz=UTC)
                await self.runtime_store.save_run(run)
                await self._emit(
                    run=run,
                    event_type=EventType.APPROVAL_RECORDED,
                    payload={"status": "pending", "tool_name": call.tool_name},
                )
                return RunOutput(run=run, state=state)

        await self._emit(
            run=run,
            event_type=EventType.TOOL_BATCH_STARTED,
            payload={"tool_calls": [call.model_dump(mode="json") for call in prepared_calls]},
        )

        tool_context = self.tool_context_factory(state=state)
        try:
            tool_started = time.perf_counter()
            result = await self.scheduler.execute(prepared_calls, context=tool_context)
            metrics["tool_latency_ms"] += int((time.perf_counter() - tool_started) * 1000)
        except ContextVersionConflict as exc:
            messages.append(
                ConversationMessage(
                    role="system",
                    content=f"Write plan invalidated: {exc}. Re-plan before mutating.",
                )
            )
            return None

        for observation in result.observations:
            observation = await self._persist_observation_if_needed(
                observation,
                tool_context=tool_context,
            )
            state.tool_calls_made += 1
            await self._emit(
                run=run,
                event_type=EventType.TOOL_COMPLETED,
                payload=observation.model_dump(mode="json"),
            )
            messages.append(
                ConversationMessage(
                    role="tool",
                    name=observation.tool_name,
                    content=observation.content,
                    metadata={"call_id": observation.call_id},
                )
            )
            self._remember_discovered_tools_from_observation(state=state, observation=observation)
            recent_observations.append(observation)
            if len(recent_observations) > self.settings.recent_observation_limit:
                del recent_observations[:-self.settings.recent_observation_limit]

        state.write_calls_made += result.write_calls
        run.context_version = state.context_version
        run.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_run(run)
        await self._emit(
            run=run,
            event_type=EventType.TOOL_BATCH_APPLIED,
            payload={
                "applied_modifiers": [item.model_dump(mode="json") for item in result.applied_modifiers],
                "context_version": result.context_version,
            },
        )
        await self.runtime_store.save_checkpoint(
            run.run_id,
            RunCheckpoint(state=state, messages=messages, last_prompt_hash=prompt_hash),
        )
        return None

    async def _build_prompt(
        self,
        *,
        state: LoopState,
        messages: list[ConversationMessage],
        memory_pointers,
        recent_observations,
        metrics: dict[str, int | bool],
    ) -> tuple[str, str]:
        detailed_tool_specs = self._detailed_tool_specs_from_state(state)
        segments = build_prompt_segments(
            tool_specs=self.registry.list_specs(),
            detailed_tool_specs=detailed_tool_specs,
            current_time=datetime.now(tz=UTC).isoformat(),
            workspace_state=str(self.settings.workspace_root.resolve()),
            memory_pointers=memory_pointers,
            conversation=messages,
            recent_observations=recent_observations,
            conversation_window=self.settings.conversation_window_messages,
            recent_observation_limit=self.settings.recent_observation_limit,
            tool_prompt_compact_threshold=self.settings.tool_prompt_compact_threshold,
        )
        static_key = ":".join(segment.hash for segment in segments if segment.stable)
        static_result = await self.cache.get_with_meta(f"compiled_static_prompt_cache:{static_key}")
        static_prompt = static_result.value
        if static_result.source == CacheSource.MISS:
            metrics["prompt_cache_misses"] += 1
        else:
            metrics["prompt_cache_hits"] += 1
        if static_prompt is None:
            static_prompt = "".join(segment.content for segment in segments if segment.stable)
            await self.cache.set(f"compiled_static_prompt_cache:{static_key}", static_prompt)
        tool_contract = next(segment for segment in segments if segment.name == "tool_contract_pack")
        await self.cache.set(
            f"tool_contract_cache:{tool_contract.hash}",
            tool_contract.content,
        )
        metrics["tool_contract_cache_writes"] += 1
        dynamic_prompt = compile_prompt([segment for segment in segments if not segment.stable])
        full_prompt = static_prompt + dynamic_prompt
        prompt_hash = sha256(full_prompt.encode("utf-8")).hexdigest()
        return prompt_hash, full_prompt

    def _remember_detailed_tools(
        self,
        *,
        state: LoopState,
        tool_names: list[str],
    ) -> None:
        selected = state.metadata.get("detailed_tool_names")
        available_tool_names = {tool.spec.name for tool in self.registry.list()}
        known_names = [
            str(item)
            for item in selected
            if isinstance(item, str) and item in available_tool_names
        ] if isinstance(selected, list) else []
        seen = set(known_names)
        for tool_name in tool_names:
            if tool_name in seen or tool_name not in available_tool_names:
                continue
            seen.add(tool_name)
            known_names.append(tool_name)
        state.metadata["detailed_tool_names"] = known_names

    def _remember_discovered_tools_from_observation(
        self,
        *,
        state: LoopState,
        observation: ToolObservation,
    ) -> None:
        matched = observation.data.get("matched_tool_names")
        if observation.tool_name != "tool_search" or not isinstance(matched, list):
            return
        self._remember_detailed_tools(
            state=state,
            tool_names=[item for item in matched if isinstance(item, str)],
        )

    def _detailed_tool_specs_from_state(self, state: LoopState) -> list:
        selected = state.metadata.get("detailed_tool_names")
        if not isinstance(selected, list):
            return []
        specs = []
        for item in selected:
            if not isinstance(item, str):
                continue
            try:
                specs.append(self.registry.get(item).spec)
            except KeyError:
                continue
        return specs

    def _recent_observations_from_messages(
        self,
        messages: list[ConversationMessage],
    ) -> list[ToolObservation]:
        observations: list[ToolObservation] = []
        for message in reversed(messages):
            if message.role != "tool":
                continue
            observations.append(
                ToolObservation(
                    call_id=str(message.metadata.get("call_id", "replayed")),
                    tool_name=message.name or "tool",
                    success=True,
                    content=message.content,
                )
            )
            if len(observations) >= self.settings.recent_observation_limit:
                break
        observations.reverse()
        return observations

    async def _persist_observation_if_needed(
        self,
        observation: ToolObservation,
        *,
        tool_context: ToolExecutionContext,
    ) -> ToolObservation:
        if observation.offload_key:
            return observation
        spec = self.registry.get(observation.tool_name).spec
        threshold = min(
            self.settings.tool_result_persist_threshold_chars,
            spec.max_result_chars,
        )
        if len(observation.content) <= threshold:
            return observation

        handle = await tool_context.object_store.put_text(
            "tool-results",
            observation.content,
            key=observation.call_id,
        )
        preview = observation.content[: self.settings.tool_result_preview_chars]
        remainder = max(0, len(observation.content) - len(preview))
        rendered = (
            "<persisted-output>\n"
            f"Tool output too large ({len(observation.content)} chars). "
            f"Full output is offloaded. Use "
            f'load_offloaded_result(handle="{handle}", offset=0, max_chars=4000) '
            "to inspect it.\n\n"
            f"{preview}"
            + ("\n...\n" if remainder > 0 else "\n")
            + "</persisted-output>"
        )
        updated_data = {
            **observation.data,
            "persisted": True,
            "original_size": len(observation.content),
        }
        return observation.model_copy(
            update={
                "content": rendered,
                "offload_key": handle,
                "data": updated_data,
            }
        )

    def _is_context_overflow_error(self, exc: Exception) -> bool:
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
        if status_code == 413:
            return True
        text = str(exc).lower()
        return any(
            marker in text
            for marker in (
                "413",
                "context too long",
                "context length",
                "prompt too long",
                "max context",
                "maximum context length",
            )
        )

    async def _persist_metrics(
        self,
        *,
        run: RunRecord,
        state: LoopState,
        started: float,
        metrics: dict[str, int | bool],
    ) -> None:
        record = RunMetricsRecord(
            run_id=run.run_id,
            session_id=run.session_id,
            status=run.status,
            iterations=state.iteration,
            tool_calls=state.tool_calls_made,
            write_calls=state.write_calls_made,
            input_tokens=state.token_usage.input_tokens,
            output_tokens=state.token_usage.output_tokens,
            cached_tokens=state.token_usage.cached_tokens,
            prompt_cache_hits=int(metrics["prompt_cache_hits"]),
            prompt_cache_misses=int(metrics["prompt_cache_misses"]),
            tool_contract_cache_writes=int(metrics["tool_contract_cache_writes"]),
            model_latency_ms=int(metrics["model_latency_ms"]),
            tool_latency_ms=int(metrics["tool_latency_ms"]),
            wall_clock_ms=int((time.monotonic() - started) * 1000),
            compaction_count=int(metrics["compaction_count"]),
            memory_pointer_count=int(metrics["memory_pointer_count"]),
            budget_exhausted=bool(metrics["budget_exhausted"]),
            metadata={
                "final_status": run.status.value,
                "context_version": state.context_version,
            },
        )
        record = self.metrics_service.finalize_metrics(record)
        await self.runtime_store.save_run_metrics(record)

    async def _emit_streaming_message(
        self,
        *,
        run: RunRecord,
        message: str,
        action_type: str,
        token_usage: dict[str, int],
    ) -> None:
        built = ""
        for delta in self._iter_message_chunks(message):
            built += delta
            await self._emit(
                run=run,
                event_type=EventType.MODEL_STREAM_DELTA,
                payload={
                    "delta": delta,
                    "content": built,
                    "action_type": action_type,
                    "token_usage": token_usage,
                },
            )

    def _iter_message_chunks(self, message: str):
        buffer = ""
        target = 18
        delimiters = set(" \n\t,.!?;:，。！？；：")
        for char in message:
            buffer += char
            if len(buffer) >= target and char in delimiters:
                yield buffer
                buffer = ""
        if buffer:
            yield buffer

    def _validate_thinking_blocks(self, *, run: RunRecord, turn: ModelTurn) -> None:
        thinking_blocks = turn.thinking_blocks
        if not thinking_blocks:
            return
        max_thinking_length = int(run.metadata.get("max_thinking_length", 0) or 0)
        if max_thinking_length <= 0:
            raise RuntimeError("thinking blocks require max_thinking_length > 0")
        has_following_content = bool((turn.message or "").strip()) or bool(turn.tool_calls)
        if not has_following_content:
            raise RuntimeError("thinking blocks may not be the final content block in a turn")

    def _enforce_budget(
        self,
        state: LoopState,
        *,
        budget: LoopBudget,
        started: float,
    ) -> None:
        if state.iteration >= budget.max_loops:
            raise RuntimeError("maximum loop budget reached")
        if state.tool_calls_made >= budget.max_tool_calls:
            raise RuntimeError("maximum tool-call budget reached")
        if state.write_calls_made >= budget.max_write_calls:
            raise RuntimeError("maximum write-call budget reached")
        if state.token_usage.total >= budget.token_budget:
            raise RuntimeError("token budget reached")
        if time.monotonic() - started >= budget.wall_clock_budget_seconds:
            raise RuntimeError("wall clock budget reached")

    async def _finalize(
        self,
        *,
        run: RunRecord,
        state: LoopState,
        status: RunStatus,
        output: str,
    ) -> RunOutput:
        if run.mode == RunMode.PLAN and status == RunStatus.COMPLETED:
            plan = await self.plan_service.build_plan(
                run=run,
                source_message=output,
                confirmed=bool(run.metadata.get("confirm_plan", False)),
            )
            run.metadata["plan_id"] = plan.plan_id
            run.metadata["plan_status"] = plan.status.value
            await self._emit(
                run=run,
                event_type=EventType.PLAN_GENERATED,
                payload=plan.model_dump(mode="json"),
            )
        state.status = status
        state.final_output = output
        run.status = status
        run.final_output = output
        run.context_version = state.context_version
        run.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_run(run)
        await self.runtime_store.delete_checkpoint(run.run_id)
        await self._emit(
            run=run,
            event_type=EventType.MEMORY_COMMITTED,
            payload={"summary": output[:500]},
        )
        await self._emit(
            run=run,
            event_type=EventType.RUN_COMPLETED if status == RunStatus.COMPLETED else EventType.RUN_FAILED,
            payload={"status": status.value, "output": output},
        )
        return RunOutput(run=run, state=state)

    async def _emit(self, *, run: RunRecord, event_type: EventType, payload: dict) -> None:
        await self.runtime_store.append_event(
            EventRecord(
                run_id=run.run_id,
                session_id=run.session_id,
                event_type=event_type,
                payload=payload,
            )
        )
