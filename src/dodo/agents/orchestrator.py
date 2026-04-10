from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dodo.agents.base import DEFAULT_AGENT_TASK_BLUEPRINTS
from dodo.agents.dispatcher import OrchestrationDispatcher
from dodo.agents.executor_pool import AgentExecutorPool
from dodo.agents.registry import AgentProfileRegistry
from dodo.core.types import (
    AgentProfile,
    AgentTaskRecord,
    AgentTaskStatus,
    OrchestrationEventRecord,
    OrchestrationEventType,
    OrchestrationInput,
    OrchestrationOutput,
    OrchestrationRecord,
    OrchestrationStatus,
    RunInput,
    RunMode,
    RunStatus,
)
from dodo.storage.repositories import RuntimeStore

if TYPE_CHECKING:
    from dodo.core.run_service import RunService
    from dodo.settings import Settings


class OrchestrationServiceError(RuntimeError):
    pass


class OrchestrationNotFoundError(OrchestrationServiceError):
    pass


class OrchestrationOutputEnvelope(OrchestrationOutput):
    pass


class OrchestrationService:
    def __init__(
        self,
        *,
        settings: Settings,
        runtime_store: RuntimeStore,
        run_service: RunService,
        registry: AgentProfileRegistry | None = None,
        dispatcher: OrchestrationDispatcher | None = None,
    ) -> None:
        self.settings = settings
        self.runtime_store = runtime_store
        self.run_service = run_service
        self.registry = registry or AgentProfileRegistry()
        self.dispatcher = dispatcher or OrchestrationDispatcher()
        self._orchestration_tasks: dict[str, asyncio.Task[None]] = {}
        self._task_monitors: dict[str, asyncio.Task[None]] = {}

    async def create_orchestration(
        self,
        input_data: OrchestrationInput,
    ) -> OrchestrationOutputEnvelope:
        session = await self.runtime_store.get_session(input_data.session_id)
        if session is None:
            raise OrchestrationServiceError(f"unknown session_id: {input_data.session_id}")

        orchestration = OrchestrationRecord(
            session_id=input_data.session_id,
            input_text=input_data.input_text,
            status=OrchestrationStatus.RUNNING,
            metadata={
                **input_data.metadata,
                "continue_on_failure": input_data.continue_on_failure,
                "max_parallel_agents": input_data.max_parallel_agents or self.settings.max_parallel_agents,
            },
        )
        tasks = self._build_tasks(orchestration, input_data)
        await self.runtime_store.save_orchestration(orchestration)
        for task in tasks:
            await self.runtime_store.save_agent_task(task)
        await self._append_event(
            orchestration,
            OrchestrationEventType.ORCHESTRATION_CREATED,
            {
                "input_text": orchestration.input_text,
                "task_count": len(tasks),
            },
        )
        for task in tasks:
            await self._append_event(
                orchestration,
                OrchestrationEventType.TASK_CREATED,
                {
                    "task_id": task.task_id,
                    "profile": task.profile.value,
                    "title": task.title,
                    "depends_on": task.depends_on,
                },
            )
        self._spawn_orchestration(orchestration.orchestration_id)
        return OrchestrationOutputEnvelope(orchestration=orchestration, tasks=tasks)

    async def get_orchestration(self, orchestration_id: str) -> OrchestrationOutputEnvelope | None:
        orchestration = await self.runtime_store.get_orchestration(orchestration_id)
        if orchestration is None:
            return None
        tasks = await self.runtime_store.list_agent_tasks(orchestration_id)
        return OrchestrationOutputEnvelope(orchestration=orchestration, tasks=tasks)

    async def list_orchestrations(self, session_id: str | None = None) -> list[OrchestrationRecord]:
        return await self.runtime_store.list_orchestrations(session_id=session_id)

    async def list_events(self, orchestration_id: str) -> list[OrchestrationEventRecord]:
        return await self.runtime_store.list_orchestration_events(orchestration_id)

    async def pause_orchestration(self, orchestration_id: str) -> OrchestrationOutputEnvelope:
        orchestration = await self._require_orchestration(orchestration_id)
        if orchestration.status not in {OrchestrationStatus.RUNNING, OrchestrationStatus.CREATED}:
            raise OrchestrationServiceError("Only running orchestrations can be paused.")
        orchestration.status = OrchestrationStatus.PAUSED
        orchestration.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_orchestration(orchestration)
        await self._append_event(
            orchestration,
            OrchestrationEventType.ORCHESTRATION_PAUSED,
            {},
        )
        return await self.get_orchestration(orchestration_id)  # type: ignore[return-value]

    async def resume_orchestration(self, orchestration_id: str) -> OrchestrationOutputEnvelope:
        orchestration = await self._require_orchestration(orchestration_id)
        if orchestration.status != OrchestrationStatus.PAUSED:
            raise OrchestrationServiceError("Only paused orchestrations can be resumed.")
        orchestration.status = OrchestrationStatus.RUNNING
        orchestration.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_orchestration(orchestration)
        await self._append_event(
            orchestration,
            OrchestrationEventType.ORCHESTRATION_RESUMED,
            {},
        )
        self._spawn_orchestration(orchestration_id)
        return await self.get_orchestration(orchestration_id)  # type: ignore[return-value]

    async def cancel_orchestration(self, orchestration_id: str) -> OrchestrationOutputEnvelope:
        orchestration = await self._require_orchestration(orchestration_id)
        if orchestration.status in {
            OrchestrationStatus.COMPLETED,
            OrchestrationStatus.FAILED,
            OrchestrationStatus.CANCELED,
        }:
            raise OrchestrationServiceError("Orchestration is already finished.")
        orchestration.status = OrchestrationStatus.CANCELED
        orchestration.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_orchestration(orchestration)
        tasks = await self.runtime_store.list_agent_tasks(orchestration_id)
        for task in tasks:
            if task.status == AgentTaskStatus.PENDING:
                task.status = AgentTaskStatus.CANCELED
                task.updated_at = datetime.now(tz=UTC)
                await self.runtime_store.save_agent_task(task)
                await self._append_event(
                    orchestration,
                    OrchestrationEventType.TASK_CANCELED,
                    {"task_id": task.task_id, "title": task.title},
                )
        await self._append_event(
            orchestration,
            OrchestrationEventType.ORCHESTRATION_CANCELED,
            {},
        )
        return await self.get_orchestration(orchestration_id)  # type: ignore[return-value]

    def _build_tasks(
        self,
        orchestration: OrchestrationRecord,
        input_data: OrchestrationInput,
    ) -> list[AgentTaskRecord]:
        tasks: list[AgentTaskRecord] = []
        profile_to_task_id: dict[str, str] = {}
        if input_data.tasks:
            for item in input_data.tasks:
                task = AgentTaskRecord(
                    orchestration_id=orchestration.orchestration_id,
                    session_id=orchestration.session_id,
                    profile=item.profile,
                    title=item.title or self.registry.get(item.profile).title,
                    input_text=item.input_text or input_data.input_text,
                    metadata=item.metadata,
                )
                tasks.append(task)
                profile_to_task_id[item.profile.value] = task.task_id
            for task, item in zip(tasks, input_data.tasks, strict=False):
                task.depends_on = [
                    profile_to_task_id.get(dep, dep)
                    for dep in item.depends_on
                ]
        else:
            for blueprint in DEFAULT_AGENT_TASK_BLUEPRINTS:
                task = AgentTaskRecord(
                    orchestration_id=orchestration.orchestration_id,
                    session_id=orchestration.session_id,
                    profile=blueprint.profile,
                    title=blueprint.title,
                    input_text=input_data.input_text,
                    metadata={"auto_generated": True},
                )
                tasks.append(task)
                profile_to_task_id[blueprint.profile.value] = task.task_id
            for task, blueprint in zip(tasks, DEFAULT_AGENT_TASK_BLUEPRINTS, strict=False):
                task.depends_on = [
                    profile_to_task_id[profile.value]
                    for profile in blueprint.depends_on_profiles
                ]
        return tasks

    def _spawn_orchestration(self, orchestration_id: str) -> None:
        existing = self._orchestration_tasks.get(orchestration_id)
        if existing is not None and not existing.done():
            return
        task = asyncio.create_task(self._dispatch(orchestration_id))
        self._orchestration_tasks[orchestration_id] = task

        def _cleanup(done_task: asyncio.Task[None]) -> None:
            self._orchestration_tasks.pop(orchestration_id, None)
            try:
                done_task.result()
            except Exception:
                pass

        task.add_done_callback(_cleanup)

    async def _dispatch(self, orchestration_id: str) -> None:
        while True:
            orchestration = await self.runtime_store.get_orchestration(orchestration_id)
            if orchestration is None:
                return
            if orchestration.status in {
                OrchestrationStatus.COMPLETED,
                OrchestrationStatus.FAILED,
                OrchestrationStatus.CANCELED,
            }:
                return
            if orchestration.status == OrchestrationStatus.PAUSED:
                await asyncio.sleep(0.05)
                continue

            tasks = await self.runtime_store.list_agent_tasks(orchestration_id)
            running_count = len(
                [
                    task
                    for task in tasks
                    if task.status in {AgentTaskStatus.RUNNING, AgentTaskStatus.WAITING_APPROVAL}
                ]
            )
            failed_tasks = [task for task in tasks if task.status == AgentTaskStatus.FAILED]
            if failed_tasks and not orchestration.metadata.get("continue_on_failure", False):
                await self._cancel_pending_tasks(orchestration, tasks)
                running_count = len(
                    [
                        task
                        for task in tasks
                        if task.status in {AgentTaskStatus.RUNNING, AgentTaskStatus.WAITING_APPROVAL}
                    ]
                )
                if running_count == 0:
                    await self._mark_failed(orchestration, failed_tasks[0].result_summary or "Task failed.")
                    return

            runnable = self.dispatcher.runnable_tasks(tasks)
            pool = AgentExecutorPool(
                int(orchestration.metadata.get("max_parallel_agents", self.settings.max_parallel_agents))
            )
            for task in runnable[: pool.available_slots(running_count)]:
                await self._start_task(orchestration, task, tasks)
                running_count += 1

            tasks = await self.runtime_store.list_agent_tasks(orchestration_id)
            unresolved = [
                task
                for task in tasks
                if task.status in {
                    AgentTaskStatus.PENDING,
                    AgentTaskStatus.RUNNING,
                    AgentTaskStatus.WAITING_APPROVAL,
                }
            ]
            if not unresolved:
                failed_tasks = [task for task in tasks if task.status == AgentTaskStatus.FAILED]
                if failed_tasks:
                    await self._mark_failed(orchestration, failed_tasks[0].result_summary or "Task failed.")
                else:
                    await self._mark_completed(orchestration, tasks)
                return
            await asyncio.sleep(0.05)

    async def _start_task(
        self,
        orchestration: OrchestrationRecord,
        task: AgentTaskRecord,
        all_tasks: list[AgentTaskRecord],
    ) -> None:
        dependency_results = [
            item for item in all_tasks if item.task_id in task.depends_on and item.result_summary
        ]
        task.status = AgentTaskStatus.RUNNING
        task.updated_at = datetime.now(tz=UTC)
        task.input_text = self.registry.build_input(
            goal=orchestration.input_text,
            task=task,
            dependency_results=dependency_results,
        )
        await self.runtime_store.save_agent_task(task)
        await self._append_event(
            orchestration,
            OrchestrationEventType.TASK_STARTED,
            {"task_id": task.task_id, "profile": task.profile.value, "title": task.title},
        )
        result = await self.run_service.create_run(
            RunInput(
                session_id=orchestration.session_id,
                input_text=task.input_text,
                mode=RunMode.AUTO,
                orchestration_id=orchestration.orchestration_id,
                task_id=task.task_id,
                task_profile=task.profile.value,
            )
        )
        task.run_id = result.run.run_id
        task.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_agent_task(task)
        self._spawn_task_monitor(orchestration.orchestration_id, task.task_id, result.run.run_id)

    def _spawn_task_monitor(self, orchestration_id: str, task_id: str, run_id: str) -> None:
        key = f"{orchestration_id}:{task_id}"
        existing = self._task_monitors.get(key)
        if existing is not None and not existing.done():
            return
        task = asyncio.create_task(self._monitor_task(orchestration_id, task_id, run_id))
        self._task_monitors[key] = task

        def _cleanup(done_task: asyncio.Task[None]) -> None:
            self._task_monitors.pop(key, None)
            try:
                done_task.result()
            except Exception:
                pass

        task.add_done_callback(_cleanup)

    async def _monitor_task(self, orchestration_id: str, task_id: str, run_id: str) -> None:
        while True:
            orchestration = await self.runtime_store.get_orchestration(orchestration_id)
            task = await self.runtime_store.get_agent_task(task_id)
            run = await self.run_service.get_run(run_id)
            if orchestration is None or task is None or run is None:
                return
            if run.status == RunStatus.WAITING_APPROVAL and task.status != AgentTaskStatus.WAITING_APPROVAL:
                task.status = AgentTaskStatus.WAITING_APPROVAL
                task.updated_at = datetime.now(tz=UTC)
                await self.runtime_store.save_agent_task(task)
                await self._append_event(
                    orchestration,
                    OrchestrationEventType.TASK_WAITING_APPROVAL,
                    {"task_id": task.task_id, "run_id": run_id},
                )
            elif run.status == RunStatus.RUNNING and task.status == AgentTaskStatus.WAITING_APPROVAL:
                task.status = AgentTaskStatus.RUNNING
                task.updated_at = datetime.now(tz=UTC)
                await self.runtime_store.save_agent_task(task)
            elif run.status == RunStatus.COMPLETED:
                task.status = AgentTaskStatus.COMPLETED
                task.result_summary = run.final_output or "Completed without final output."
                task.updated_at = datetime.now(tz=UTC)
                await self.runtime_store.save_agent_task(task)
                await self._append_event(
                    orchestration,
                    OrchestrationEventType.TASK_COMPLETED,
                    {
                        "task_id": task.task_id,
                        "run_id": run_id,
                        "result_summary": task.result_summary,
                    },
                )
                return
            elif run.status in {RunStatus.FAILED, RunStatus.ABORTED}:
                task.status = AgentTaskStatus.FAILED
                task.result_summary = run.error or run.final_output or "Task failed."
                task.updated_at = datetime.now(tz=UTC)
                await self.runtime_store.save_agent_task(task)
                await self._append_event(
                    orchestration,
                    OrchestrationEventType.TASK_FAILED,
                    {
                        "task_id": task.task_id,
                        "run_id": run_id,
                        "error": task.result_summary,
                    },
                )
                return
            await asyncio.sleep(0.05)

    async def _cancel_pending_tasks(
        self,
        orchestration: OrchestrationRecord,
        tasks: list[AgentTaskRecord],
    ) -> None:
        for task in tasks:
            if task.status != AgentTaskStatus.PENDING:
                continue
            task.status = AgentTaskStatus.CANCELED
            task.updated_at = datetime.now(tz=UTC)
            await self.runtime_store.save_agent_task(task)
            await self._append_event(
                orchestration,
                OrchestrationEventType.TASK_CANCELED,
                {"task_id": task.task_id, "title": task.title},
            )

    async def _mark_completed(
        self,
        orchestration: OrchestrationRecord,
        tasks: list[AgentTaskRecord],
    ) -> None:
        orchestration.status = OrchestrationStatus.COMPLETED
        orchestration.final_output = self._merge_results(tasks)
        orchestration.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_orchestration(orchestration)
        await self._append_event(
            orchestration,
            OrchestrationEventType.ORCHESTRATION_COMPLETED,
            {"final_output": orchestration.final_output},
        )

    async def _mark_failed(self, orchestration: OrchestrationRecord, error: str) -> None:
        if orchestration.status == OrchestrationStatus.CANCELED:
            return
        orchestration.status = OrchestrationStatus.FAILED
        orchestration.error = error
        orchestration.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_orchestration(orchestration)
        await self._append_event(
            orchestration,
            OrchestrationEventType.ORCHESTRATION_FAILED,
            {"error": error},
        )

    async def _append_event(
        self,
        orchestration: OrchestrationRecord,
        event_type: OrchestrationEventType,
        payload: dict,
    ) -> OrchestrationEventRecord:
        return await self.runtime_store.append_orchestration_event(
            OrchestrationEventRecord(
                orchestration_id=orchestration.orchestration_id,
                session_id=orchestration.session_id,
                event_type=event_type,
                payload=payload,
            )
        )

    async def _require_orchestration(self, orchestration_id: str) -> OrchestrationRecord:
        orchestration = await self.runtime_store.get_orchestration(orchestration_id)
        if orchestration is None:
            raise OrchestrationNotFoundError(f"Unknown orchestration_id: {orchestration_id}")
        return orchestration

    def _merge_results(self, tasks: list[AgentTaskRecord]) -> str:
        completed = [task for task in tasks if task.status == AgentTaskStatus.COMPLETED]
        if not completed:
            return "No completed task results were produced."
        parts = []
        for task in completed:
            parts.append(
                f"## {task.title} ({task.profile.value})\n{task.result_summary or 'No result summary.'}"
            )
        return "\n\n".join(parts)
