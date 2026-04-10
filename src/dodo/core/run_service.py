from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

from dodo.core.query_loop import QueryLoop
from dodo.core.types import (
    AuditEvent,
    EventRecord,
    EventType,
    LoopState,
    RunInput,
    RunMetricsRecord,
    RunMode,
    RunOutput,
    RunRecord,
    RunStatus,
    SessionRecord,
)
from dodo.memory.service import MemoryService
from dodo.metrics.service import MetricsService
from dodo.plan.service import PlanNotFoundError, PlanService
from dodo.settings import Settings
from dodo.storage.object_store import FileObjectStore
from dodo.storage.repositories import RuntimeStore


class RunService:
    def __init__(
        self,
        *,
        settings: Settings,
        runtime_store: RuntimeStore,
        query_loop: QueryLoop,
        memory_service: MemoryService,
        plan_service: PlanService,
        metrics_service: MetricsService,
        object_store: FileObjectStore,
    ) -> None:
        self.settings = settings
        self.runtime_store = runtime_store
        self.query_loop = query_loop
        self.memory_service = memory_service
        self.plan_service = plan_service
        self.metrics_service = metrics_service
        self.object_store = object_store
        self._background_tasks: dict[str, asyncio.Task[None]] = {}

    async def create_session(self, metadata: dict[str, Any] | None = None) -> SessionRecord:
        session = SessionRecord(metadata=metadata or {})
        await self.runtime_store.save_session(session)
        await self.runtime_store.append_event(
            EventRecord(
                run_id="session_bootstrap",
                session_id=session.session_id,
                event_type=EventType.SESSION_CREATED,
                payload=session.model_dump(mode="json"),
            )
        )
        return session

    async def list_sessions(self) -> list[SessionRecord]:
        return await self.runtime_store.list_sessions()

    async def delete_session(self, session_id: str) -> None:
        await self.runtime_store.delete_session(session_id)

    async def create_run(self, input_data: RunInput) -> RunOutput:
        session = await self.runtime_store.get_session(input_data.session_id)
        if session is None:
            raise ValueError(f"unknown session_id: {input_data.session_id}")
        run = RunRecord(
            session_id=input_data.session_id,
            input_text=input_data.input_text,
            mode=input_data.mode,
            status=RunStatus.RUNNING,
            metadata={
                "composer_intents": input_data.composer_intents.model_dump(mode="json"),
                "attachment_ids": input_data.attachment_ids,
                "confirm_plan": input_data.confirm_plan,
                "max_thinking_length": input_data.max_thinking_length,
                "plan_run_id": input_data.plan_run_id,
                "plan_id": input_data.plan_id,
                "orchestration_id": input_data.orchestration_id,
                "task_id": input_data.task_id,
                "task_profile": input_data.task_profile,
            },
        )
        await self.runtime_store.save_run(run)
        await self.runtime_store.append_event(
            EventRecord(
                run_id=run.run_id,
                session_id=run.session_id,
                event_type=EventType.RUN_CREATED,
                payload=input_data.model_dump(mode="json"),
            )
        )
        state = LoopState(
            run_id=run.run_id,
            session_id=run.session_id,
            status=RunStatus.RUNNING,
        )
        self._spawn(run.run_id, self._execute_run(run))
        return RunOutput(run=run, state=state)

    async def approve_run(
        self,
        run_id: str,
        *,
        approved: bool,
        operator: str = "user",
    ) -> RunOutput:
        run = await self.runtime_store.get_run(run_id)
        if run is None:
            raise ValueError(f"unknown run_id: {run_id}")
        checkpoint = await self.runtime_store.get_checkpoint(run_id)
        if checkpoint is None:
            raise ValueError(f"run {run_id} has no pending checkpoint")
        await self.runtime_store.save_approval(
            run_id,
            {"approved": approved, "operator": operator, "recorded_at": datetime.now(tz=UTC).isoformat()},
        )
        await self.runtime_store.append_event(
            EventRecord(
                run_id=run.run_id,
                session_id=run.session_id,
                event_type=EventType.APPROVAL_RECORDED,
                payload={"approved": approved, "operator": operator},
            )
        )
        if not approved:
            run.status = RunStatus.ABORTED
            run.final_output = "User rejected the pending approval request."
            run.updated_at = datetime.now(tz=UTC)
            await self.runtime_store.save_run(run)
            await self.runtime_store.delete_checkpoint(run_id)
            return RunOutput(
                run=run,
                state=checkpoint.state,
            )
        run.status = RunStatus.RUNNING
        run.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_run(run)
        checkpoint.state.status = RunStatus.RUNNING
        self._spawn(run.run_id, self._execute_run(run, checkpoint=checkpoint))
        return RunOutput(run=run, state=checkpoint.state)

    async def get_run(self, run_id: str) -> RunRecord | None:
        return await self.runtime_store.get_run(run_id)

    async def get_run_metrics(self, run_id: str) -> RunMetricsRecord | None:
        return await self.runtime_store.get_run_metrics(run_id)

    async def list_run_metrics(self, session_id: str | None = None) -> list[RunMetricsRecord]:
        return await self.runtime_store.list_run_metrics(session_id=session_id)

    async def get_cost_report(self, session_id: str | None = None) -> dict[str, Any]:
        records = await self.runtime_store.list_run_metrics(session_id=session_id)
        return self.metrics_service.build_cost_report(records, session_id=session_id)

    async def list_runs(self, session_id: str) -> list[RunRecord]:
        return await self.runtime_store.list_runs(session_id=session_id)

    async def list_events(self, run_id: str) -> list[EventRecord]:
        return await self.runtime_store.list_events(run_id)

    async def get_plan(self, run_id: str):
        return await self.plan_service.get_plan(run_id)

    async def update_plan(self, run_id: str, payload: dict[str, Any]):
        return await self.plan_service.update_plan(run_id, payload)

    async def execute_plan(self, run_id: str, *, operator: str = "user") -> RunOutput:
        plan = await self.plan_service.get_plan(run_id)
        if plan is None:
            raise PlanNotFoundError(f"Unknown plan run_id: {run_id}")
        plan = await self.plan_service.update_plan(run_id, {"confirmed": True})
        result = await self.create_run(
            RunInput(
                session_id=plan.session_id,
                input_text=self.plan_service.execution_prompt(plan),
                mode=RunMode.AUTO,
                plan_run_id=run_id,
                plan_id=plan.plan_id,
            )
        )
        await self.plan_service.mark_executed(run_id, executed_run_id=result.run.run_id)
        await self.runtime_store.append_event(
            EventRecord(
                run_id=run_id,
                session_id=plan.session_id,
                event_type=EventType.PLAN_EXECUTED,
                payload={
                    "operator": operator,
                    "executed_run_id": result.run.run_id,
                    "plan_id": plan.plan_id,
                },
            )
        )
        return result

    async def subscribe_events(self, run_id: str):
        return await self.runtime_store.subscribe_events(run_id)

    async def unsubscribe_events(self, run_id: str, queue) -> None:
        await self.runtime_store.unsubscribe_events(run_id, queue)

    async def search_memory(self, query: str) -> list:
        return await self.memory_service.search_history(query)

    async def list_audits(self, run_id: str | None = None) -> list[AuditEvent]:
        return await self.runtime_store.list_audits(run_id)

    async def get_audit(self, audit_id: str) -> AuditEvent | None:
        return await self.runtime_store.get_audit(audit_id)

    async def export_audits(
        self,
        *,
        run_id: str | None = None,
        export_format: str = "jsonl",
    ) -> dict[str, Any]:
        audits = await self.runtime_store.list_audits(run_id)
        if export_format not in {"jsonl", "json"}:
            raise ValueError(f"unsupported export format: {export_format}")
        if export_format == "json":
            content = json.dumps(
                [audit.model_dump(mode="json") for audit in audits],
                ensure_ascii=False,
                indent=2,
            )
        else:
            content = "\n".join(
                json.dumps(audit.model_dump(mode="json"), ensure_ascii=False)
                for audit in audits
            )
        handle = await self.object_store.put_text(
            "audit-exports",
            content,
            key=f"{run_id or 'all'}_{export_format}",
        )
        return {
            "count": len(audits),
            "format": export_format,
            "handle": handle,
            "content": content,
        }

    def _spawn(self, run_id: str, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks[run_id] = task

        def _cleanup(done_task: asyncio.Task[None]) -> None:
            self._background_tasks.pop(run_id, None)
            try:
                done_task.result()
            except Exception:
                pass

        task.add_done_callback(_cleanup)

    async def _execute_run(self, run: RunRecord, checkpoint=None) -> None:
        try:
            await self.query_loop.run(run, checkpoint=checkpoint)
        except Exception as exc:
            run.status = RunStatus.FAILED
            run.error = str(exc)
            run.updated_at = datetime.now(tz=UTC)
            await self.runtime_store.save_run(run)
            await self.runtime_store.append_event(
                EventRecord(
                    run_id=run.run_id,
                    session_id=run.session_id,
                    event_type=EventType.RUN_FAILED,
                    payload={"error": str(exc)},
                )
            )
            metrics = await self.runtime_store.get_run_metrics(run.run_id)
            if metrics is not None:
                metrics.status = RunStatus.FAILED
                metrics.updated_at = datetime.now(tz=UTC)
                metrics.metadata = {**metrics.metadata, "error": str(exc)}
                await self.runtime_store.save_run_metrics(metrics)
