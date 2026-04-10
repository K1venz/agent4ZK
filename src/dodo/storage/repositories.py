from __future__ import annotations

import asyncio
import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any, Protocol

import aiosqlite

from dodo.core.types import (
    AgentTaskRecord,
    ApiTokenRecord,
    AuditEvent,
    AuthUserRecord,
    EditOperationRecord,
    EventRecord,
    ImageAnalysisRecord,
    McpServerRecord,
    McpToolRecord,
    OrchestrationEventRecord,
    OrchestrationRecord,
    PlanArtifact,
    PluginInstallRecord,
    PluginPermissionRecord,
    PluginRecord,
    RunCheckpoint,
    RunMetricsRecord,
    RunRecord,
    SessionRecord,
    TestRunRecord,
    UploadedFileRecord,
)
from dodo.settings import Settings


class RuntimeStore(Protocol):
    async def save_session(self, session: SessionRecord) -> SessionRecord: ...
    async def get_session(self, session_id: str) -> SessionRecord | None: ...
    async def list_sessions(self) -> list[SessionRecord]: ...
    async def delete_session(self, session_id: str) -> None: ...

    async def save_run(self, run: RunRecord) -> RunRecord: ...
    async def get_run(self, run_id: str) -> RunRecord | None: ...
    async def list_runs(self, session_id: str | None = None) -> list[RunRecord]: ...

    async def append_event(self, event: EventRecord) -> EventRecord: ...
    async def list_events(self, run_id: str) -> list[EventRecord]: ...
    async def subscribe_events(self, run_id: str) -> asyncio.Queue[EventRecord]: ...
    async def unsubscribe_events(self, run_id: str, queue: asyncio.Queue[EventRecord]) -> None: ...

    async def append_audit(self, audit: AuditEvent) -> AuditEvent: ...
    async def list_audits(self, run_id: str | None = None) -> list[AuditEvent]: ...
    async def get_audit(self, audit_id: str) -> AuditEvent | None: ...

    async def save_checkpoint(self, run_id: str, checkpoint: RunCheckpoint) -> None: ...
    async def get_checkpoint(self, run_id: str) -> RunCheckpoint | None: ...
    async def delete_checkpoint(self, run_id: str) -> None: ...

    async def save_approval(self, run_id: str, approval: dict[str, Any]) -> None: ...
    async def get_approval(self, run_id: str) -> dict[str, Any] | None: ...

    async def save_file(self, file_record: UploadedFileRecord) -> UploadedFileRecord: ...
    async def get_file(self, file_id: str) -> UploadedFileRecord | None: ...
    async def list_files(self, session_id: str | None = None) -> list[UploadedFileRecord]: ...

    async def save_edit(self, edit_record: EditOperationRecord) -> EditOperationRecord: ...
    async def get_edit(self, edit_id: str) -> EditOperationRecord | None: ...
    async def save_plan(self, plan: PlanArtifact) -> PlanArtifact: ...
    async def get_plan(self, run_id: str) -> PlanArtifact | None: ...
    async def save_run_metrics(self, metrics: RunMetricsRecord) -> RunMetricsRecord: ...
    async def get_run_metrics(self, run_id: str) -> RunMetricsRecord | None: ...
    async def list_run_metrics(self, session_id: str | None = None) -> list[RunMetricsRecord]: ...
    async def save_test_run(self, test_run: TestRunRecord) -> TestRunRecord: ...
    async def get_test_run(self, test_run_id: str) -> TestRunRecord | None: ...
    async def list_test_runs(
        self, session_id: str | None = None, run_id: str | None = None
    ) -> list[TestRunRecord]: ...
    async def save_mcp_server(self, server: McpServerRecord) -> McpServerRecord: ...
    async def get_mcp_server(self, server_id: str) -> McpServerRecord | None: ...
    async def list_mcp_servers(self) -> list[McpServerRecord]: ...
    async def delete_mcp_server(self, server_id: str) -> None: ...
    async def save_mcp_tool(self, tool: McpToolRecord) -> McpToolRecord: ...
    async def list_mcp_tools(self, server_id: str) -> list[McpToolRecord]: ...
    async def delete_mcp_tools(self, server_id: str) -> None: ...
    async def save_plugin(self, plugin: PluginRecord) -> PluginRecord: ...
    async def get_plugin(self, plugin_id: str) -> PluginRecord | None: ...
    async def list_plugins(self) -> list[PluginRecord]: ...
    async def save_plugin_install(self, install: PluginInstallRecord) -> PluginInstallRecord: ...
    async def list_plugin_installs(self, plugin_id: str) -> list[PluginInstallRecord]: ...
    async def save_plugin_permission(self, permission: PluginPermissionRecord) -> PluginPermissionRecord: ...
    async def list_plugin_permissions(self, plugin_id: str) -> list[PluginPermissionRecord]: ...
    async def delete_plugin_permissions(self, plugin_id: str) -> None: ...
    async def save_image_analysis(self, record: ImageAnalysisRecord) -> ImageAnalysisRecord: ...
    async def list_image_analyses(self, file_id: str) -> list[ImageAnalysisRecord]: ...
    async def save_user(self, user: AuthUserRecord) -> AuthUserRecord: ...
    async def get_user(self, user_id: str) -> AuthUserRecord | None: ...
    async def get_user_by_username(self, username: str) -> AuthUserRecord | None: ...
    async def list_users(self) -> list[AuthUserRecord]: ...
    async def save_api_token(self, token: ApiTokenRecord) -> ApiTokenRecord: ...
    async def get_api_token_by_hash(self, token_hash: str) -> ApiTokenRecord | None: ...
    async def list_api_tokens(self, user_id: str) -> list[ApiTokenRecord]: ...
    async def save_orchestration(self, orchestration: OrchestrationRecord) -> OrchestrationRecord: ...
    async def get_orchestration(self, orchestration_id: str) -> OrchestrationRecord | None: ...
    async def list_orchestrations(self, session_id: str | None = None) -> list[OrchestrationRecord]: ...
    async def save_agent_task(self, task: AgentTaskRecord) -> AgentTaskRecord: ...
    async def get_agent_task(self, task_id: str) -> AgentTaskRecord | None: ...
    async def list_agent_tasks(self, orchestration_id: str) -> list[AgentTaskRecord]: ...
    async def append_orchestration_event(
        self, event: OrchestrationEventRecord
    ) -> OrchestrationEventRecord: ...
    async def list_orchestration_events(
        self, orchestration_id: str
    ) -> list[OrchestrationEventRecord]: ...


class _EventStreamingMixin:
    def __init__(self) -> None:
        self.event_subscribers: dict[str, set[asyncio.Queue[EventRecord]]] = defaultdict(set)

    async def subscribe_events(self, run_id: str) -> asyncio.Queue[EventRecord]:
        queue: asyncio.Queue[EventRecord] = asyncio.Queue()
        self.event_subscribers[run_id].add(queue)
        return queue

    async def unsubscribe_events(self, run_id: str, queue: asyncio.Queue[EventRecord]) -> None:
        subscribers = self.event_subscribers.get(run_id)
        if subscribers is None:
            return
        subscribers.discard(queue)
        if not subscribers:
            self.event_subscribers.pop(run_id, None)

    async def _publish_event(self, event: EventRecord) -> None:
        for queue in list(self.event_subscribers.get(event.run_id, set())):
            queue.put_nowait(event)


class InMemoryRuntimeStore(_EventStreamingMixin):
    def __init__(self, history_root: Path, *, archive_events: bool = True) -> None:
        super().__init__()
        self.sessions: dict[str, SessionRecord] = {}
        self.runs: dict[str, RunRecord] = {}
        self.events: dict[str, list[EventRecord]] = defaultdict(list)
        self.audits: dict[str, list[AuditEvent]] = defaultdict(list)
        self.checkpoints: dict[str, RunCheckpoint] = {}
        self.approvals: dict[str, dict[str, Any]] = {}
        self.files: dict[str, UploadedFileRecord] = {}
        self.edits: dict[str, EditOperationRecord] = {}
        self.plans: dict[str, PlanArtifact] = {}
        self.run_metrics: dict[str, RunMetricsRecord] = {}
        self.test_runs: dict[str, TestRunRecord] = {}
        self.mcp_servers: dict[str, McpServerRecord] = {}
        self.mcp_tools: dict[str, McpToolRecord] = {}
        self.plugins: dict[str, PluginRecord] = {}
        self.plugin_installs: dict[str, list[PluginInstallRecord]] = defaultdict(list)
        self.plugin_permissions: dict[str, list[PluginPermissionRecord]] = defaultdict(list)
        self.image_analyses: dict[str, list[ImageAnalysisRecord]] = defaultdict(list)
        self.users: dict[str, AuthUserRecord] = {}
        self.api_tokens: dict[str, ApiTokenRecord] = {}
        self.orchestrations: dict[str, OrchestrationRecord] = {}
        self.agent_tasks: dict[str, AgentTaskRecord] = {}
        self.orchestration_events: dict[str, list[OrchestrationEventRecord]] = defaultdict(list)
        self.history_root = history_root
        self.archive_events = archive_events
        self.history_root.mkdir(parents=True, exist_ok=True)

    async def save_session(self, session: SessionRecord) -> SessionRecord:
        self.sessions[session.session_id] = session
        return session

    async def get_session(self, session_id: str) -> SessionRecord | None:
        return self.sessions.get(session_id)

    async def list_sessions(self) -> list[SessionRecord]:
        return sorted(
            self.sessions.values(),
            key=lambda item: item.created_at,
            reverse=True,
        )

    async def delete_session(self, session_id: str) -> None:
        self.sessions.pop(session_id, None)
        run_ids = [run.run_id for run in self.runs.values() if run.session_id == session_id]
        file_ids = [file.file_id for file in self.files.values() if file.session_id == session_id]
        orchestration_ids = [
            orchestration.orchestration_id
            for orchestration in self.orchestrations.values()
            if orchestration.session_id == session_id
        ]

        for run_id in run_ids:
            self.runs.pop(run_id, None)
            self.events.pop(run_id, None)
            self.audits.pop(run_id, None)
            self.checkpoints.pop(run_id, None)
            self.approvals.pop(run_id, None)
            self.plans.pop(run_id, None)
            self.run_metrics.pop(run_id, None)
            self.event_subscribers.pop(run_id, None)

        session_bootstrap_events = self.events.get("session_bootstrap")
        if session_bootstrap_events is not None:
            self.events["session_bootstrap"] = [
                event for event in session_bootstrap_events if event.session_id != session_id
            ]
            if not self.events["session_bootstrap"]:
                self.events.pop("session_bootstrap", None)

        self.edits = {
            edit_id: record
            for edit_id, record in self.edits.items()
            if record.session_id != session_id and record.run_id not in set(run_ids)
        }
        self.test_runs = {
            test_id: record
            for test_id, record in self.test_runs.items()
            if record.session_id != session_id and record.run_id not in set(run_ids)
        }
        self.files = {
            file_id: record
            for file_id, record in self.files.items()
            if record.session_id != session_id
        }
        for file_id in file_ids:
            self.image_analyses.pop(file_id, None)
        self.image_analyses = defaultdict(
            list,
            {
                file_id: records
                for file_id, records in self.image_analyses.items()
                if not any(record.session_id == session_id for record in records)
            },
        )
        self.orchestrations = {
            orchestration_id: record
            for orchestration_id, record in self.orchestrations.items()
            if record.session_id != session_id
        }
        self.agent_tasks = {
            task_id: record
            for task_id, record in self.agent_tasks.items()
            if record.session_id != session_id and record.orchestration_id not in set(orchestration_ids)
        }
        self.orchestration_events = defaultdict(
            list,
            {
                orchestration_id: records
                for orchestration_id, records in self.orchestration_events.items()
                if orchestration_id not in set(orchestration_ids)
            },
        )

    async def save_run(self, run: RunRecord) -> RunRecord:
        self.runs[run.run_id] = run
        return run

    async def get_run(self, run_id: str) -> RunRecord | None:
        return self.runs.get(run_id)

    async def list_runs(self, session_id: str | None = None) -> list[RunRecord]:
        runs = self.runs.values()
        if session_id is not None:
            runs = [run for run in runs if run.session_id == session_id]
        return sorted(runs, key=lambda item: item.created_at, reverse=True)

    async def append_event(self, event: EventRecord) -> EventRecord:
        self.events[event.run_id].append(event)
        await self._publish_event(event)
        if self.archive_events:
            await self._archive_event(event)
        return event

    async def list_events(self, run_id: str) -> list[EventRecord]:
        return list(self.events.get(run_id, []))

    async def append_audit(self, audit: AuditEvent) -> AuditEvent:
        self.audits[audit.run_id].append(audit)
        return audit

    async def list_audits(self, run_id: str | None = None) -> list[AuditEvent]:
        if run_id is not None:
            return list(self.audits.get(run_id, []))
        items = [audit for audits in self.audits.values() for audit in audits]
        return sorted(items, key=lambda item: item.created_at)

    async def get_audit(self, audit_id: str) -> AuditEvent | None:
        for audits in self.audits.values():
            for audit in audits:
                if audit.audit_id == audit_id:
                    return audit
        return None

    async def save_checkpoint(self, run_id: str, checkpoint: RunCheckpoint) -> None:
        self.checkpoints[run_id] = checkpoint

    async def get_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        return self.checkpoints.get(run_id)

    async def delete_checkpoint(self, run_id: str) -> None:
        self.checkpoints.pop(run_id, None)

    async def save_approval(self, run_id: str, approval: dict[str, Any]) -> None:
        self.approvals[run_id] = approval

    async def get_approval(self, run_id: str) -> dict[str, Any] | None:
        return self.approvals.get(run_id)

    async def save_file(self, file_record: UploadedFileRecord) -> UploadedFileRecord:
        self.files[file_record.file_id] = file_record
        return file_record

    async def get_file(self, file_id: str) -> UploadedFileRecord | None:
        return self.files.get(file_id)

    async def list_files(self, session_id: str | None = None) -> list[UploadedFileRecord]:
        records = list(self.files.values())
        if session_id is not None:
            records = [item for item in records if item.session_id == session_id]
        return sorted(records, key=lambda item: item.created_at, reverse=True)

    async def save_edit(self, edit_record: EditOperationRecord) -> EditOperationRecord:
        self.edits[edit_record.edit_id] = edit_record
        return edit_record

    async def get_edit(self, edit_id: str) -> EditOperationRecord | None:
        return self.edits.get(edit_id)

    async def save_plan(self, plan: PlanArtifact) -> PlanArtifact:
        self.plans[plan.run_id] = plan
        return plan

    async def get_plan(self, run_id: str) -> PlanArtifact | None:
        return self.plans.get(run_id)

    async def save_run_metrics(self, metrics: RunMetricsRecord) -> RunMetricsRecord:
        self.run_metrics[metrics.run_id] = metrics
        return metrics

    async def get_run_metrics(self, run_id: str) -> RunMetricsRecord | None:
        return self.run_metrics.get(run_id)

    async def list_run_metrics(self, session_id: str | None = None) -> list[RunMetricsRecord]:
        items = self.run_metrics.values()
        if session_id is not None:
            items = [item for item in items if item.session_id == session_id]
        return sorted(items, key=lambda item: item.created_at, reverse=True)

    async def save_test_run(self, test_run: TestRunRecord) -> TestRunRecord:
        self.test_runs[test_run.test_run_id] = test_run
        return test_run

    async def get_test_run(self, test_run_id: str) -> TestRunRecord | None:
        return self.test_runs.get(test_run_id)

    async def list_test_runs(
        self,
        session_id: str | None = None,
        run_id: str | None = None,
    ) -> list[TestRunRecord]:
        items = self.test_runs.values()
        if session_id is not None:
            items = [item for item in items if item.session_id == session_id]
        if run_id is not None:
            items = [item for item in items if item.run_id == run_id]
        return sorted(items, key=lambda item: item.created_at, reverse=True)

    async def save_mcp_server(self, server: McpServerRecord) -> McpServerRecord:
        self.mcp_servers[server.server_id] = server
        return server

    async def get_mcp_server(self, server_id: str) -> McpServerRecord | None:
        return self.mcp_servers.get(server_id)

    async def list_mcp_servers(self) -> list[McpServerRecord]:
        return sorted(self.mcp_servers.values(), key=lambda item: item.created_at, reverse=True)

    async def delete_mcp_server(self, server_id: str) -> None:
        self.mcp_servers.pop(server_id, None)
        for tool_id in [tool_id for tool_id, tool in self.mcp_tools.items() if tool.server_id == server_id]:
            self.mcp_tools.pop(tool_id, None)

    async def save_mcp_tool(self, tool: McpToolRecord) -> McpToolRecord:
        self.mcp_tools[tool.tool_id] = tool
        return tool

    async def list_mcp_tools(self, server_id: str) -> list[McpToolRecord]:
        items = [item for item in self.mcp_tools.values() if item.server_id == server_id]
        return sorted(items, key=lambda item: item.created_at, reverse=True)

    async def delete_mcp_tools(self, server_id: str) -> None:
        for tool_id in [tool_id for tool_id, tool in self.mcp_tools.items() if tool.server_id == server_id]:
            self.mcp_tools.pop(tool_id, None)

    async def save_plugin(self, plugin: PluginRecord) -> PluginRecord:
        self.plugins[plugin.plugin_id] = plugin
        return plugin

    async def get_plugin(self, plugin_id: str) -> PluginRecord | None:
        return self.plugins.get(plugin_id)

    async def list_plugins(self) -> list[PluginRecord]:
        return sorted(self.plugins.values(), key=lambda item: item.created_at, reverse=True)

    async def save_plugin_install(self, install: PluginInstallRecord) -> PluginInstallRecord:
        installs = [
            item for item in self.plugin_installs[install.plugin_id] if item.install_id != install.install_id
        ]
        installs.append(install)
        installs.sort(key=lambda item: item.installed_at, reverse=True)
        self.plugin_installs[install.plugin_id] = installs
        return install

    async def list_plugin_installs(self, plugin_id: str) -> list[PluginInstallRecord]:
        return list(self.plugin_installs.get(plugin_id, []))

    async def save_plugin_permission(self, permission: PluginPermissionRecord) -> PluginPermissionRecord:
        items = [
            item
            for item in self.plugin_permissions[permission.plugin_id]
            if item.permission_id != permission.permission_id and item.permission != permission.permission
        ]
        items.append(permission)
        items.sort(key=lambda item: item.created_at)
        self.plugin_permissions[permission.plugin_id] = items
        return permission

    async def list_plugin_permissions(self, plugin_id: str) -> list[PluginPermissionRecord]:
        return list(self.plugin_permissions.get(plugin_id, []))

    async def delete_plugin_permissions(self, plugin_id: str) -> None:
        self.plugin_permissions.pop(plugin_id, None)

    async def save_image_analysis(self, record: ImageAnalysisRecord) -> ImageAnalysisRecord:
        items = [item for item in self.image_analyses[record.file_id] if item.analysis_id != record.analysis_id]
        items.append(record)
        items.sort(key=lambda item: item.created_at, reverse=True)
        self.image_analyses[record.file_id] = items
        return record

    async def list_image_analyses(self, file_id: str) -> list[ImageAnalysisRecord]:
        return list(self.image_analyses.get(file_id, []))

    async def save_user(self, user: AuthUserRecord) -> AuthUserRecord:
        self.users[user.user_id] = user
        return user

    async def get_user(self, user_id: str) -> AuthUserRecord | None:
        return self.users.get(user_id)

    async def get_user_by_username(self, username: str) -> AuthUserRecord | None:
        for user in self.users.values():
            if user.username == username:
                return user
        return None

    async def list_users(self) -> list[AuthUserRecord]:
        return sorted(self.users.values(), key=lambda item: item.created_at)

    async def save_api_token(self, token: ApiTokenRecord) -> ApiTokenRecord:
        self.api_tokens[token.token_id] = token
        return token

    async def get_api_token_by_hash(self, token_hash: str) -> ApiTokenRecord | None:
        for token in self.api_tokens.values():
            if token.token_hash == token_hash:
                return token
        return None

    async def list_api_tokens(self, user_id: str) -> list[ApiTokenRecord]:
        return sorted(
            [item for item in self.api_tokens.values() if item.user_id == user_id],
            key=lambda item: item.created_at,
            reverse=True,
        )

    async def save_orchestration(self, orchestration: OrchestrationRecord) -> OrchestrationRecord:
        self.orchestrations[orchestration.orchestration_id] = orchestration
        return orchestration

    async def get_orchestration(self, orchestration_id: str) -> OrchestrationRecord | None:
        return self.orchestrations.get(orchestration_id)

    async def list_orchestrations(self, session_id: str | None = None) -> list[OrchestrationRecord]:
        items = self.orchestrations.values()
        if session_id is not None:
            items = [item for item in items if item.session_id == session_id]
        return sorted(items, key=lambda item: item.created_at, reverse=True)

    async def save_agent_task(self, task: AgentTaskRecord) -> AgentTaskRecord:
        self.agent_tasks[task.task_id] = task
        return task

    async def get_agent_task(self, task_id: str) -> AgentTaskRecord | None:
        return self.agent_tasks.get(task_id)

    async def list_agent_tasks(self, orchestration_id: str) -> list[AgentTaskRecord]:
        items = [
            item for item in self.agent_tasks.values() if item.orchestration_id == orchestration_id
        ]
        return sorted(items, key=lambda item: item.created_at)

    async def append_orchestration_event(
        self,
        event: OrchestrationEventRecord,
    ) -> OrchestrationEventRecord:
        self.orchestration_events[event.orchestration_id].append(event)
        return event

    async def list_orchestration_events(
        self,
        orchestration_id: str,
    ) -> list[OrchestrationEventRecord]:
        return list(self.orchestration_events.get(orchestration_id, []))

    async def _archive_event(self, event: EventRecord) -> None:
        session_dir = self.history_root / event.session_id
        session_dir.mkdir(parents=True, exist_ok=True)
        path = session_dir / f"{event.run_id}.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event.model_dump(mode="json"), ensure_ascii=False))
            handle.write("\n")


class SqliteRuntimeStore(_EventStreamingMixin):
    def __init__(self, *, database_url: str, history_root: Path) -> None:
        super().__init__()
        self.database_url = database_url
        self.database_path = _sqlite_path_from_url(database_url)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.history_root = history_root
        self.history_root.mkdir(parents=True, exist_ok=True)
        self._initialize_schema()

    async def save_session(self, session: SessionRecord) -> SessionRecord:
        payload = session.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into sessions (session_id, created_at, metadata_json)
                values (?, ?, ?)
                on conflict(session_id) do update set
                  created_at=excluded.created_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    session.session_id,
                    payload["created_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return session

    async def get_session(self, session_id: str) -> SessionRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "select session_id, created_at, metadata_json from sessions where session_id = ?",
                (session_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return SessionRecord.model_validate(
            {
                "session_id": row[0],
                "created_at": row[1],
                "metadata": _json_load(row[2]),
            }
        )

    async def list_sessions(self) -> list[SessionRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                "select session_id, created_at, metadata_json from sessions order by created_at desc"
            )
            rows = await cursor.fetchall()
        return [
            SessionRecord.model_validate(
                {
                    "session_id": row[0],
                    "created_at": row[1],
                    "metadata": _json_load(row[2]),
                }
            )
            for row in rows
        ]

    async def delete_session(self, session_id: str) -> None:
        async with self._connect() as db:
            run_rows = await (await db.execute(
                "select run_id from runs where session_id = ?",
                (session_id,),
            )).fetchall()
            run_ids = [row[0] for row in run_rows]

            file_rows = await (await db.execute(
                "select file_id from uploaded_files where session_id = ?",
                (session_id,),
            )).fetchall()
            file_ids = [row[0] for row in file_rows]

            plan_rows = await (await db.execute(
                "select plan_id from run_plans where session_id = ?",
                (session_id,),
            )).fetchall()
            plan_ids = [row[0] for row in plan_rows]

            orchestration_rows = await (await db.execute(
                "select orchestration_id from orchestrations where session_id = ?",
                (session_id,),
            )).fetchall()
            orchestration_ids = [row[0] for row in orchestration_rows]

            await db.execute("delete from events where session_id = ?", (session_id,))
            await db.execute("delete from uploaded_files where session_id = ?", (session_id,))
            await db.execute("delete from image_analyses where session_id = ?", (session_id,))
            await db.execute("delete from edits where session_id = ?", (session_id,))
            await db.execute("delete from plan_steps where plan_id in (select plan_id from run_plans where session_id = ?)", (session_id,))
            await db.execute("delete from run_plans where session_id = ?", (session_id,))
            await db.execute("delete from run_metrics where session_id = ?", (session_id,))
            await db.execute("delete from test_runs where session_id = ?", (session_id,))
            await db.execute("delete from agent_tasks where session_id = ?", (session_id,))
            await db.execute("delete from orchestration_events where session_id = ?", (session_id,))
            await db.execute("delete from orchestrations where session_id = ?", (session_id,))

            if run_ids:
                placeholders = ",".join("?" for _ in run_ids)
                await db.execute(f"delete from audits where run_id in ({placeholders})", run_ids)
                await db.execute(f"delete from checkpoints where run_id in ({placeholders})", run_ids)
                await db.execute(f"delete from approvals where run_id in ({placeholders})", run_ids)
                await db.execute(
                    f"delete from edits where run_id in ({placeholders})",
                    run_ids,
                )
                await db.execute(
                    f"delete from plan_steps where plan_id in (select plan_id from run_plans where run_id in ({placeholders}))",
                    run_ids,
                )
                await db.execute(
                    f"delete from run_plans where run_id in ({placeholders})",
                    run_ids,
                )
                await db.execute(
                    f"delete from run_metrics where run_id in ({placeholders})",
                    run_ids,
                )
                await db.execute(
                    f"delete from test_runs where run_id in ({placeholders})",
                    run_ids,
                )
                await db.execute(f"delete from events where run_id in ({placeholders})", run_ids)
                await db.execute(f"delete from runs where run_id in ({placeholders})", run_ids)

            if file_ids:
                placeholders = ",".join("?" for _ in file_ids)
                await db.execute(
                    f"delete from image_analyses where file_id in ({placeholders})",
                    file_ids,
                )

            if plan_ids:
                placeholders = ",".join("?" for _ in plan_ids)
                await db.execute(
                    f"delete from plan_steps where plan_id in ({placeholders})",
                    plan_ids,
                )

            if orchestration_ids:
                placeholders = ",".join("?" for _ in orchestration_ids)
                await db.execute(
                    f"delete from agent_tasks where orchestration_id in ({placeholders})",
                    orchestration_ids,
                )
                await db.execute(
                    f"delete from orchestration_events where orchestration_id in ({placeholders})",
                    orchestration_ids,
                )

            await db.execute("delete from sessions where session_id = ?", (session_id,))
            await db.commit()

        for run_id in run_ids:
            self.event_subscribers.pop(run_id, None)

    async def save_run(self, run: RunRecord) -> RunRecord:
        payload = run.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into runs (
                  run_id, session_id, status, mode, created_at, updated_at, input_text,
                  final_output, error, context_version, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(run_id) do update set
                  session_id=excluded.session_id,
                  status=excluded.status,
                  mode=excluded.mode,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  input_text=excluded.input_text,
                  final_output=excluded.final_output,
                  error=excluded.error,
                  context_version=excluded.context_version,
                  metadata_json=excluded.metadata_json
                """,
                (
                    run.run_id,
                    run.session_id,
                    run.status.value,
                    run.mode.value,
                    payload["created_at"],
                    payload["updated_at"],
                    run.input_text,
                    run.final_output,
                    run.error,
                    run.context_version,
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return run

    async def get_run(self, run_id: str) -> RunRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select run_id, session_id, status, mode, created_at, updated_at, input_text,
                       final_output, error, context_version, metadata_json
                from runs
                where run_id = ?
                """,
                (run_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return _run_from_row(row)

    async def list_runs(self, session_id: str | None = None) -> list[RunRecord]:
        query = """
            select run_id, session_id, status, mode, created_at, updated_at, input_text,
                   final_output, error, context_version, metadata_json
            from runs
        """
        params: tuple[Any, ...] = ()
        if session_id is not None:
            query += " where session_id = ?"
            params = (session_id,)
        query += " order by created_at desc"
        async with self._connect() as db:
            cursor = await db.execute(query, params)
            rows = await cursor.fetchall()
        return [_run_from_row(row) for row in rows]

    async def append_event(self, event: EventRecord) -> EventRecord:
        payload = event.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into events (event_id, run_id, session_id, event_type, payload_json, created_at)
                values (?, ?, ?, ?, ?, ?)
                on conflict(event_id) do nothing
                """,
                (
                    event.event_id,
                    event.run_id,
                    event.session_id,
                    event.event_type.value,
                    _json_dump(payload["payload"]),
                    payload["created_at"],
                ),
            )
            await db.commit()
        await self._publish_event(event)
        await self._archive_event(event)
        return event

    async def list_events(self, run_id: str) -> list[EventRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select event_id, run_id, session_id, event_type, payload_json, created_at
                from events
                where run_id = ?
                order by created_at asc
                """,
                (run_id,),
            )
            rows = await cursor.fetchall()
        return [
            EventRecord.model_validate(
                {
                    "event_id": row[0],
                    "run_id": row[1],
                    "session_id": row[2],
                    "event_type": row[3],
                    "payload": _json_load(row[4]),
                    "created_at": row[5],
                }
            )
            for row in rows
        ]

    async def append_audit(self, audit: AuditEvent) -> AuditEvent:
        payload = audit.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into audits (
                  audit_id, run_id, prompt_hash, tool_name, tool_args_hash, evidence_refs_json,
                  policy_result, classifier_score, final_decision, mode, operator, created_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(audit_id) do update set
                  run_id=excluded.run_id,
                  prompt_hash=excluded.prompt_hash,
                  tool_name=excluded.tool_name,
                  tool_args_hash=excluded.tool_args_hash,
                  evidence_refs_json=excluded.evidence_refs_json,
                  policy_result=excluded.policy_result,
                  classifier_score=excluded.classifier_score,
                  final_decision=excluded.final_decision,
                  mode=excluded.mode,
                  operator=excluded.operator,
                  created_at=excluded.created_at
                """,
                (
                    audit.audit_id,
                    audit.run_id,
                    audit.prompt_hash,
                    audit.tool_name,
                    audit.tool_args_hash,
                    _json_dump(payload["evidence_refs"]),
                    audit.policy_result,
                    audit.classifier_score,
                    audit.final_decision.value,
                    audit.mode.value,
                    audit.operator,
                    payload["created_at"],
                ),
            )
            await db.commit()
        return audit

    async def list_audits(self, run_id: str | None = None) -> list[AuditEvent]:
        query = """
                select audit_id, run_id, prompt_hash, tool_name, tool_args_hash, evidence_refs_json,
                       policy_result, classifier_score, final_decision, mode, operator, created_at
                from audits
                """
        params: tuple[Any, ...] = ()
        if run_id is not None:
            query += " where run_id = ?"
            params = (run_id,)
        query += " order by created_at asc"
        async with self._connect() as db:
            cursor = await db.execute(query, params)
            rows = await cursor.fetchall()
        return [
            AuditEvent.model_validate(
                {
                    "audit_id": row[0],
                    "run_id": row[1],
                    "prompt_hash": row[2],
                    "tool_name": row[3],
                    "tool_args_hash": row[4],
                    "evidence_refs": _json_load(row[5]),
                    "policy_result": row[6],
                    "classifier_score": row[7],
                    "final_decision": row[8],
                    "mode": row[9],
                    "operator": row[10],
                    "created_at": row[11],
                }
            )
            for row in rows
        ]

    async def get_audit(self, audit_id: str) -> AuditEvent | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select audit_id, run_id, prompt_hash, tool_name, tool_args_hash, evidence_refs_json,
                       policy_result, classifier_score, final_decision, mode, operator, created_at
                from audits
                where audit_id = ?
                """,
                (audit_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return AuditEvent.model_validate(
            {
                "audit_id": row[0],
                "run_id": row[1],
                "prompt_hash": row[2],
                "tool_name": row[3],
                "tool_args_hash": row[4],
                "evidence_refs": _json_load(row[5]),
                "policy_result": row[6],
                "classifier_score": row[7],
                "final_decision": row[8],
                "mode": row[9],
                "operator": row[10],
                "created_at": row[11],
            }
        )

    async def save_checkpoint(self, run_id: str, checkpoint: RunCheckpoint) -> None:
        async with self._connect() as db:
            await db.execute(
                """
                insert into checkpoints (
                  run_id, state_json, messages_json, pending_tool_calls_json, last_prompt_hash
                ) values (?, ?, ?, ?, ?)
                on conflict(run_id) do update set
                  state_json=excluded.state_json,
                  messages_json=excluded.messages_json,
                  pending_tool_calls_json=excluded.pending_tool_calls_json,
                  last_prompt_hash=excluded.last_prompt_hash
                """,
                (
                    run_id,
                    checkpoint.state.model_dump_json(),
                    _json_dump([item.model_dump(mode="json") for item in checkpoint.messages]),
                    _json_dump([item.model_dump(mode="json") for item in checkpoint.pending_tool_calls]),
                    checkpoint.last_prompt_hash,
                ),
            )
            await db.commit()

    async def get_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select state_json, messages_json, pending_tool_calls_json, last_prompt_hash
                from checkpoints
                where run_id = ?
                """,
                (run_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return RunCheckpoint.model_validate(
            {
                "state": json.loads(row[0]),
                "messages": _json_load(row[1]),
                "pending_tool_calls": _json_load(row[2]),
                "last_prompt_hash": row[3],
            }
        )

    async def delete_checkpoint(self, run_id: str) -> None:
        async with self._connect() as db:
            await db.execute("delete from checkpoints where run_id = ?", (run_id,))
            await db.commit()

    async def save_approval(self, run_id: str, approval: dict[str, Any]) -> None:
        async with self._connect() as db:
            await db.execute(
                """
                insert into approvals (run_id, approval_json)
                values (?, ?)
                on conflict(run_id) do update set approval_json=excluded.approval_json
                """,
                (run_id, _json_dump(approval)),
            )
            await db.commit()

    async def get_approval(self, run_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "select approval_json from approvals where run_id = ?",
                (run_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return _json_load(row[0])

    async def save_file(self, file_record: UploadedFileRecord) -> UploadedFileRecord:
        payload = file_record.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into uploaded_files (
                  file_id, session_id, name, content_type, size, storage_handle, created_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(file_id) do update set
                  session_id=excluded.session_id,
                  name=excluded.name,
                  content_type=excluded.content_type,
                  size=excluded.size,
                  storage_handle=excluded.storage_handle,
                  created_at=excluded.created_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    file_record.file_id,
                    file_record.session_id,
                    file_record.name,
                    file_record.content_type,
                    file_record.size,
                    file_record.storage_handle,
                    payload["created_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return file_record

    async def get_file(self, file_id: str) -> UploadedFileRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select file_id, session_id, name, content_type, size, storage_handle, created_at, metadata_json
                from uploaded_files
                where file_id = ?
                """,
                (file_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return UploadedFileRecord.model_validate(
            {
                "file_id": row[0],
                "session_id": row[1],
                "name": row[2],
                "content_type": row[3],
                "size": row[4],
                "storage_handle": row[5],
                "created_at": row[6],
                "metadata": _json_load(row[7]),
            }
        )

    async def list_files(self, session_id: str | None = None) -> list[UploadedFileRecord]:
        query = """
            select file_id, session_id, name, content_type, size, storage_handle, created_at, metadata_json
            from uploaded_files
        """
        params: tuple[object, ...] = ()
        if session_id is not None:
            query += " where session_id = ?"
            params = (session_id,)
        query += " order by created_at desc"
        async with self._connect() as db:
            cursor = await db.execute(query, params)
            rows = await cursor.fetchall()
        return [
            UploadedFileRecord.model_validate(
                {
                    "file_id": row[0],
                    "session_id": row[1],
                    "name": row[2],
                    "content_type": row[3],
                    "size": row[4],
                    "storage_handle": row[5],
                    "created_at": row[6],
                    "metadata": _json_load(row[7]),
                }
            )
            for row in rows
        ]

    async def save_edit(self, edit_record: EditOperationRecord) -> EditOperationRecord:
        payload = edit_record.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into edits (
                  edit_id, session_id, run_id, path, reason, status, created_at, updated_at,
                  diff_text, original_handle, preview_handle, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(edit_id) do update set
                  session_id=excluded.session_id,
                  run_id=excluded.run_id,
                  path=excluded.path,
                  reason=excluded.reason,
                  status=excluded.status,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  diff_text=excluded.diff_text,
                  original_handle=excluded.original_handle,
                  preview_handle=excluded.preview_handle,
                  metadata_json=excluded.metadata_json
                """,
                (
                    edit_record.edit_id,
                    edit_record.session_id,
                    edit_record.run_id,
                    edit_record.path,
                    edit_record.reason,
                    edit_record.status.value,
                    payload["created_at"],
                    payload["updated_at"],
                    edit_record.diff_text,
                    edit_record.original_handle,
                    edit_record.preview_handle,
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return edit_record

    async def get_edit(self, edit_id: str) -> EditOperationRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select edit_id, session_id, run_id, path, reason, status, created_at, updated_at,
                       diff_text, original_handle, preview_handle, metadata_json
                from edits
                where edit_id = ?
                """,
                (edit_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return EditOperationRecord.model_validate(
            {
                "edit_id": row[0],
                "session_id": row[1],
                "run_id": row[2],
                "path": row[3],
                "reason": row[4],
                "status": row[5],
                "created_at": row[6],
                "updated_at": row[7],
                "diff_text": row[8],
                "original_handle": row[9],
                "preview_handle": row[10],
                "metadata": _json_load(row[11]),
            }
        )

    async def save_plan(self, plan: PlanArtifact) -> PlanArtifact:
        payload = plan.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into run_plans (
                  plan_id, run_id, session_id, title, summary, status, confirmed, executed_run_id,
                  source_message, created_at, updated_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(run_id) do update set
                  plan_id=excluded.plan_id,
                  session_id=excluded.session_id,
                  title=excluded.title,
                  summary=excluded.summary,
                  status=excluded.status,
                  confirmed=excluded.confirmed,
                  executed_run_id=excluded.executed_run_id,
                  source_message=excluded.source_message,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    plan.plan_id,
                    plan.run_id,
                    plan.session_id,
                    plan.title,
                    plan.summary,
                    plan.status.value,
                    1 if plan.confirmed else 0,
                    plan.executed_run_id,
                    plan.source_message,
                    payload["created_at"],
                    payload["updated_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.execute("delete from plan_steps where plan_id = ?", (plan.plan_id,))
            for sequence, step in enumerate(plan.steps, start=1):
                step_payload = step.model_dump(mode="json")
                await db.execute(
                    """
                    insert into plan_steps (
                      step_id, plan_id, sequence_no, title, description, status, depends_on_json, metadata_json
                    ) values (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        step.step_id,
                        plan.plan_id,
                        sequence,
                        step.title,
                        step.description,
                        step.status,
                        _json_dump(step_payload["depends_on"]),
                        _json_dump(step_payload["metadata"]),
                    ),
                )
            await db.commit()
        return plan

    async def get_plan(self, run_id: str) -> PlanArtifact | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select plan_id, run_id, session_id, title, summary, status, confirmed, executed_run_id,
                       source_message, created_at, updated_at, metadata_json
                from run_plans
                where run_id = ?
                """,
                (run_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            steps_cursor = await db.execute(
                """
                select step_id, title, description, status, depends_on_json, metadata_json
                from plan_steps
                where plan_id = ?
                order by sequence_no asc
                """,
                (row[0],),
            )
            step_rows = await steps_cursor.fetchall()
        return PlanArtifact.model_validate(
            {
                "plan_id": row[0],
                "run_id": row[1],
                "session_id": row[2],
                "title": row[3],
                "summary": row[4],
                "status": row[5],
                "confirmed": bool(row[6]),
                "executed_run_id": row[7],
                "source_message": row[8],
                "created_at": row[9],
                "updated_at": row[10],
                "metadata": _json_load(row[11]),
                "steps": [
                    {
                        "step_id": step[0],
                        "title": step[1],
                        "description": step[2],
                        "status": step[3],
                        "depends_on": _json_load(step[4]),
                        "metadata": _json_load(step[5]),
                    }
                    for step in step_rows
                ],
            }
        )

    async def save_run_metrics(self, metrics: RunMetricsRecord) -> RunMetricsRecord:
        payload = metrics.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into run_metrics (
                  run_id, session_id, status, iterations, tool_calls, write_calls,
                  input_tokens, output_tokens, cached_tokens, prompt_cache_hits,
                  prompt_cache_misses, tool_contract_cache_writes, model_latency_ms,
                  tool_latency_ms, wall_clock_ms, compaction_count, memory_pointer_count,
                  estimated_cost_usd, budget_alert_triggered, budget_alerts_json,
                  budget_exhausted, created_at, updated_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(run_id) do update set
                  session_id=excluded.session_id,
                  status=excluded.status,
                  iterations=excluded.iterations,
                  tool_calls=excluded.tool_calls,
                  write_calls=excluded.write_calls,
                  input_tokens=excluded.input_tokens,
                  output_tokens=excluded.output_tokens,
                  cached_tokens=excluded.cached_tokens,
                  prompt_cache_hits=excluded.prompt_cache_hits,
                  prompt_cache_misses=excluded.prompt_cache_misses,
                  tool_contract_cache_writes=excluded.tool_contract_cache_writes,
                  model_latency_ms=excluded.model_latency_ms,
                  tool_latency_ms=excluded.tool_latency_ms,
                  wall_clock_ms=excluded.wall_clock_ms,
                  compaction_count=excluded.compaction_count,
                  memory_pointer_count=excluded.memory_pointer_count,
                  estimated_cost_usd=excluded.estimated_cost_usd,
                  budget_alert_triggered=excluded.budget_alert_triggered,
                  budget_alerts_json=excluded.budget_alerts_json,
                  budget_exhausted=excluded.budget_exhausted,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    metrics.run_id,
                    metrics.session_id,
                    metrics.status.value,
                    metrics.iterations,
                    metrics.tool_calls,
                    metrics.write_calls,
                    metrics.input_tokens,
                    metrics.output_tokens,
                    metrics.cached_tokens,
                    metrics.prompt_cache_hits,
                    metrics.prompt_cache_misses,
                    metrics.tool_contract_cache_writes,
                    metrics.model_latency_ms,
                    metrics.tool_latency_ms,
                    metrics.wall_clock_ms,
                    metrics.compaction_count,
                    metrics.memory_pointer_count,
                    metrics.estimated_cost_usd,
                    1 if metrics.budget_alert_triggered else 0,
                    _json_dump(metrics.budget_alerts),
                    1 if metrics.budget_exhausted else 0,
                    payload["created_at"],
                    payload["updated_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return metrics

    async def get_run_metrics(self, run_id: str) -> RunMetricsRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select run_id, session_id, status, iterations, tool_calls, write_calls,
                       input_tokens, output_tokens, cached_tokens, prompt_cache_hits,
                       prompt_cache_misses, tool_contract_cache_writes, model_latency_ms,
                       tool_latency_ms, wall_clock_ms, compaction_count, memory_pointer_count,
                       estimated_cost_usd, budget_alert_triggered, budget_alerts_json,
                       budget_exhausted, created_at, updated_at, metadata_json
                from run_metrics
                where run_id = ?
                """,
                (run_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return RunMetricsRecord.model_validate(
            {
                "run_id": row[0],
                "session_id": row[1],
                "status": row[2],
                "iterations": row[3],
                "tool_calls": row[4],
                "write_calls": row[5],
                "input_tokens": row[6],
                "output_tokens": row[7],
                "cached_tokens": row[8],
                "prompt_cache_hits": row[9],
                "prompt_cache_misses": row[10],
                "tool_contract_cache_writes": row[11],
                "model_latency_ms": row[12],
                "tool_latency_ms": row[13],
                "wall_clock_ms": row[14],
                "compaction_count": row[15],
                "memory_pointer_count": row[16],
                "estimated_cost_usd": row[17],
                "budget_alert_triggered": bool(row[18]),
                "budget_alerts": _json_load(row[19]),
                "budget_exhausted": bool(row[20]),
                "created_at": row[21],
                "updated_at": row[22],
                "metadata": _json_load(row[23]),
            }
        )

    async def list_run_metrics(self, session_id: str | None = None) -> list[RunMetricsRecord]:
        query = """
            select run_id, session_id, status, iterations, tool_calls, write_calls,
                   input_tokens, output_tokens, cached_tokens, prompt_cache_hits,
                   prompt_cache_misses, tool_contract_cache_writes, model_latency_ms,
                   tool_latency_ms, wall_clock_ms, compaction_count, memory_pointer_count,
                   estimated_cost_usd, budget_alert_triggered, budget_alerts_json,
                   budget_exhausted, created_at, updated_at, metadata_json
            from run_metrics
        """
        params: tuple[Any, ...] = ()
        if session_id is not None:
            query += " where session_id = ?"
            params = (session_id,)
        query += " order by created_at desc"
        async with self._connect() as db:
            cursor = await db.execute(query, params)
            rows = await cursor.fetchall()
        return [
            RunMetricsRecord.model_validate(
                {
                    "run_id": row[0],
                    "session_id": row[1],
                    "status": row[2],
                    "iterations": row[3],
                    "tool_calls": row[4],
                    "write_calls": row[5],
                    "input_tokens": row[6],
                    "output_tokens": row[7],
                    "cached_tokens": row[8],
                    "prompt_cache_hits": row[9],
                    "prompt_cache_misses": row[10],
                    "tool_contract_cache_writes": row[11],
                    "model_latency_ms": row[12],
                    "tool_latency_ms": row[13],
                    "wall_clock_ms": row[14],
                    "compaction_count": row[15],
                    "memory_pointer_count": row[16],
                    "estimated_cost_usd": row[17],
                    "budget_alert_triggered": bool(row[18]),
                    "budget_alerts": _json_load(row[19]),
                    "budget_exhausted": bool(row[20]),
                    "created_at": row[21],
                    "updated_at": row[22],
                    "metadata": _json_load(row[23]),
                }
            )
            for row in rows
        ]

    async def save_test_run(self, test_run: TestRunRecord) -> TestRunRecord:
        payload = test_run.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into test_runs (
                  test_run_id, session_id, run_id, framework, command, target, coverage_requested,
                  coverage_pct, status, success, exit_code, summary, raw_output_handle,
                  created_at, updated_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(test_run_id) do update set
                  session_id=excluded.session_id,
                  run_id=excluded.run_id,
                  framework=excluded.framework,
                  command=excluded.command,
                  target=excluded.target,
                  coverage_requested=excluded.coverage_requested,
                  coverage_pct=excluded.coverage_pct,
                  status=excluded.status,
                  success=excluded.success,
                  exit_code=excluded.exit_code,
                  summary=excluded.summary,
                  raw_output_handle=excluded.raw_output_handle,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    test_run.test_run_id,
                    test_run.session_id,
                    test_run.run_id,
                    test_run.framework.value,
                    test_run.command,
                    test_run.target,
                    1 if test_run.coverage_requested else 0,
                    test_run.coverage_pct,
                    test_run.status.value,
                    None if test_run.success is None else (1 if test_run.success else 0),
                    test_run.exit_code,
                    test_run.summary,
                    test_run.raw_output_handle,
                    payload["created_at"],
                    payload["updated_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return test_run

    async def get_test_run(self, test_run_id: str) -> TestRunRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select test_run_id, session_id, run_id, framework, command, target, coverage_requested,
                       coverage_pct, status, success, exit_code, summary, raw_output_handle,
                       created_at, updated_at, metadata_json
                from test_runs
                where test_run_id = ?
                """,
                (test_run_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return TestRunRecord.model_validate(
            {
                "test_run_id": row[0],
                "session_id": row[1],
                "run_id": row[2],
                "framework": row[3],
                "command": row[4],
                "target": row[5],
                "coverage_requested": bool(row[6]),
                "coverage_pct": row[7],
                "status": row[8],
                "success": None if row[9] is None else bool(row[9]),
                "exit_code": row[10],
                "summary": row[11],
                "raw_output_handle": row[12],
                "created_at": row[13],
                "updated_at": row[14],
                "metadata": _json_load(row[15]),
            }
        )

    async def list_test_runs(
        self,
        session_id: str | None = None,
        run_id: str | None = None,
    ) -> list[TestRunRecord]:
        query = """
            select test_run_id, session_id, run_id, framework, command, target, coverage_requested,
                   coverage_pct, status, success, exit_code, summary, raw_output_handle,
                   created_at, updated_at, metadata_json
            from test_runs
        """
        filters: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            filters.append("session_id = ?")
            params.append(session_id)
        if run_id is not None:
            filters.append("run_id = ?")
            params.append(run_id)
        if filters:
            query += " where " + " and ".join(filters)
        query += " order by created_at desc"
        async with self._connect() as db:
            cursor = await db.execute(query, tuple(params))
            rows = await cursor.fetchall()
        return [
            TestRunRecord.model_validate(
                {
                    "test_run_id": row[0],
                    "session_id": row[1],
                    "run_id": row[2],
                    "framework": row[3],
                    "command": row[4],
                    "target": row[5],
                    "coverage_requested": bool(row[6]),
                    "coverage_pct": row[7],
                    "status": row[8],
                    "success": None if row[9] is None else bool(row[9]),
                    "exit_code": row[10],
                    "summary": row[11],
                    "raw_output_handle": row[12],
                    "created_at": row[13],
                    "updated_at": row[14],
                    "metadata": _json_load(row[15]),
                }
            )
            for row in rows
        ]

    async def save_mcp_server(self, server: McpServerRecord) -> McpServerRecord:
        payload = server.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into mcp_servers (
                  server_id, name, transport, command, args_json, url, status, trusted,
                  local_allowlisted, created_at, updated_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(server_id) do update set
                  name=excluded.name,
                  transport=excluded.transport,
                  command=excluded.command,
                  args_json=excluded.args_json,
                  url=excluded.url,
                  status=excluded.status,
                  trusted=excluded.trusted,
                  local_allowlisted=excluded.local_allowlisted,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    server.server_id,
                    server.name,
                    server.transport.value,
                    server.command,
                    _json_dump(server.args),
                    server.url,
                    server.status.value,
                    1 if server.trusted else 0,
                    1 if server.local_allowlisted else 0,
                    payload["created_at"],
                    payload["updated_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return server

    async def get_mcp_server(self, server_id: str) -> McpServerRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select server_id, name, transport, command, args_json, url, status, trusted,
                       local_allowlisted, created_at, updated_at, metadata_json
                from mcp_servers
                where server_id = ?
                """,
                (server_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return McpServerRecord.model_validate(
            {
                "server_id": row[0],
                "name": row[1],
                "transport": row[2],
                "command": row[3],
                "args": _json_load(row[4]),
                "url": row[5],
                "status": row[6],
                "trusted": bool(row[7]),
                "local_allowlisted": bool(row[8]),
                "created_at": row[9],
                "updated_at": row[10],
                "metadata": _json_load(row[11]),
            }
        )

    async def list_mcp_servers(self) -> list[McpServerRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select server_id, name, transport, command, args_json, url, status, trusted,
                       local_allowlisted, created_at, updated_at, metadata_json
                from mcp_servers
                order by created_at desc
                """
            )
            rows = await cursor.fetchall()
        return [
            McpServerRecord.model_validate(
                {
                    "server_id": row[0],
                    "name": row[1],
                    "transport": row[2],
                    "command": row[3],
                    "args": _json_load(row[4]),
                    "url": row[5],
                    "status": row[6],
                    "trusted": bool(row[7]),
                    "local_allowlisted": bool(row[8]),
                    "created_at": row[9],
                    "updated_at": row[10],
                    "metadata": _json_load(row[11]),
                }
            )
            for row in rows
        ]

    async def delete_mcp_server(self, server_id: str) -> None:
        async with self._connect() as db:
            await db.execute("delete from mcp_tools where server_id = ?", (server_id,))
            await db.execute("delete from mcp_servers where server_id = ?", (server_id,))
            await db.commit()

    async def save_mcp_tool(self, tool: McpToolRecord) -> McpToolRecord:
        payload = tool.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into mcp_tools (
                  tool_id, server_id, name, description, input_schema_json, requires_approval,
                  enabled, created_at, updated_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(tool_id) do update set
                  server_id=excluded.server_id,
                  name=excluded.name,
                  description=excluded.description,
                  input_schema_json=excluded.input_schema_json,
                  requires_approval=excluded.requires_approval,
                  enabled=excluded.enabled,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    tool.tool_id,
                    tool.server_id,
                    tool.name,
                    tool.description,
                    _json_dump(tool.input_schema),
                    1 if tool.requires_approval else 0,
                    1 if tool.enabled else 0,
                    payload["created_at"],
                    payload["updated_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return tool

    async def list_mcp_tools(self, server_id: str) -> list[McpToolRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select tool_id, server_id, name, description, input_schema_json, requires_approval,
                       enabled, created_at, updated_at, metadata_json
                from mcp_tools
                where server_id = ?
                order by created_at asc
                """,
                (server_id,),
            )
            rows = await cursor.fetchall()
        return [
            McpToolRecord.model_validate(
                {
                    "tool_id": row[0],
                    "server_id": row[1],
                    "name": row[2],
                    "description": row[3],
                    "input_schema": _json_load(row[4]),
                    "requires_approval": bool(row[5]),
                    "enabled": bool(row[6]),
                    "created_at": row[7],
                    "updated_at": row[8],
                    "metadata": _json_load(row[9]),
                }
            )
            for row in rows
        ]

    async def delete_mcp_tools(self, server_id: str) -> None:
        async with self._connect() as db:
            await db.execute("delete from mcp_tools where server_id = ?", (server_id,))
            await db.commit()

    async def save_plugin(self, plugin: PluginRecord) -> PluginRecord:
        payload = plugin.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into plugins (
                  plugin_id, name, source, version, manifest_path, remote_url, entrypoint, status,
                  trusted, enabled, local_allowlisted, created_at, updated_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(plugin_id) do update set
                  name=excluded.name,
                  source=excluded.source,
                  version=excluded.version,
                  manifest_path=excluded.manifest_path,
                  remote_url=excluded.remote_url,
                  entrypoint=excluded.entrypoint,
                  status=excluded.status,
                  trusted=excluded.trusted,
                  enabled=excluded.enabled,
                  local_allowlisted=excluded.local_allowlisted,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    plugin.plugin_id,
                    plugin.name,
                    plugin.source.value,
                    plugin.version,
                    plugin.manifest_path,
                    plugin.remote_url,
                    plugin.entrypoint,
                    plugin.status.value,
                    1 if plugin.trusted else 0,
                    1 if plugin.enabled else 0,
                    1 if plugin.local_allowlisted else 0,
                    payload["created_at"],
                    payload["updated_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return plugin

    async def get_plugin(self, plugin_id: str) -> PluginRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select plugin_id, name, source, version, manifest_path, remote_url, entrypoint,
                       status, trusted, enabled, local_allowlisted, created_at, updated_at, metadata_json
                from plugins
                where plugin_id = ?
                """,
                (plugin_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return PluginRecord.model_validate(
            {
                "plugin_id": row[0],
                "name": row[1],
                "source": row[2],
                "version": row[3],
                "manifest_path": row[4],
                "remote_url": row[5],
                "entrypoint": row[6],
                "status": row[7],
                "trusted": bool(row[8]),
                "enabled": bool(row[9]),
                "local_allowlisted": bool(row[10]),
                "created_at": row[11],
                "updated_at": row[12],
                "metadata": _json_load(row[13]),
            }
        )

    async def list_plugins(self) -> list[PluginRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select plugin_id, name, source, version, manifest_path, remote_url, entrypoint,
                       status, trusted, enabled, local_allowlisted, created_at, updated_at, metadata_json
                from plugins
                order by created_at desc
                """
            )
            rows = await cursor.fetchall()
        return [
            PluginRecord.model_validate(
                {
                    "plugin_id": row[0],
                    "name": row[1],
                    "source": row[2],
                    "version": row[3],
                    "manifest_path": row[4],
                    "remote_url": row[5],
                    "entrypoint": row[6],
                    "status": row[7],
                    "trusted": bool(row[8]),
                    "enabled": bool(row[9]),
                    "local_allowlisted": bool(row[10]),
                    "created_at": row[11],
                    "updated_at": row[12],
                    "metadata": _json_load(row[13]),
                }
            )
            for row in rows
        ]

    async def save_plugin_install(self, install: PluginInstallRecord) -> PluginInstallRecord:
        payload = install.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into plugin_installs (
                  install_id, plugin_id, source, installed_at, metadata_json
                ) values (?, ?, ?, ?, ?)
                on conflict(install_id) do update set
                  plugin_id=excluded.plugin_id,
                  source=excluded.source,
                  installed_at=excluded.installed_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    install.install_id,
                    install.plugin_id,
                    install.source.value,
                    payload["installed_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return install

    async def list_plugin_installs(self, plugin_id: str) -> list[PluginInstallRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select install_id, plugin_id, source, installed_at, metadata_json
                from plugin_installs
                where plugin_id = ?
                order by installed_at desc
                """,
                (plugin_id,),
            )
            rows = await cursor.fetchall()
        return [
            PluginInstallRecord.model_validate(
                {
                    "install_id": row[0],
                    "plugin_id": row[1],
                    "source": row[2],
                    "installed_at": row[3],
                    "metadata": _json_load(row[4]),
                }
            )
            for row in rows
        ]

    async def save_plugin_permission(self, permission: PluginPermissionRecord) -> PluginPermissionRecord:
        payload = permission.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into plugin_permissions (
                  permission_id, plugin_id, permission, granted, created_at, updated_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?)
                on conflict(permission_id) do update set
                  plugin_id=excluded.plugin_id,
                  permission=excluded.permission,
                  granted=excluded.granted,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    permission.permission_id,
                    permission.plugin_id,
                    permission.permission,
                    1 if permission.granted else 0,
                    payload["created_at"],
                    payload["updated_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return permission

    async def list_plugin_permissions(self, plugin_id: str) -> list[PluginPermissionRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select permission_id, plugin_id, permission, granted, created_at, updated_at, metadata_json
                from plugin_permissions
                where plugin_id = ?
                order by created_at asc
                """,
                (plugin_id,),
            )
            rows = await cursor.fetchall()
        return [
            PluginPermissionRecord.model_validate(
                {
                    "permission_id": row[0],
                    "plugin_id": row[1],
                    "permission": row[2],
                    "granted": bool(row[3]),
                    "created_at": row[4],
                    "updated_at": row[5],
                    "metadata": _json_load(row[6]),
                }
            )
            for row in rows
        ]

    async def delete_plugin_permissions(self, plugin_id: str) -> None:
        async with self._connect() as db:
            await db.execute("delete from plugin_permissions where plugin_id = ?", (plugin_id,))
            await db.commit()

    async def save_image_analysis(self, record: ImageAnalysisRecord) -> ImageAnalysisRecord:
        payload = record.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into image_analyses (
                  analysis_id, file_id, session_id, mode, summary, text, created_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(analysis_id) do update set
                  file_id=excluded.file_id,
                  session_id=excluded.session_id,
                  mode=excluded.mode,
                  summary=excluded.summary,
                  text=excluded.text,
                  created_at=excluded.created_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    record.analysis_id,
                    record.file_id,
                    record.session_id,
                    record.mode,
                    record.summary,
                    record.text,
                    payload["created_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return record

    async def list_image_analyses(self, file_id: str) -> list[ImageAnalysisRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select analysis_id, file_id, session_id, mode, summary, text, created_at, metadata_json
                from image_analyses
                where file_id = ?
                order by created_at desc
                """,
                (file_id,),
            )
            rows = await cursor.fetchall()
        return [
            ImageAnalysisRecord.model_validate(
                {
                    "analysis_id": row[0],
                    "file_id": row[1],
                    "session_id": row[2],
                    "mode": row[3],
                    "summary": row[4],
                    "text": row[5],
                    "created_at": row[6],
                    "metadata": _json_load(row[7]),
                }
            )
            for row in rows
        ]

    async def save_user(self, user: AuthUserRecord) -> AuthUserRecord:
        payload = user.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into users (
                  user_id, username, role, is_active, created_at, updated_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?)
                on conflict(user_id) do update set
                  username=excluded.username,
                  role=excluded.role,
                  is_active=excluded.is_active,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    user.user_id,
                    user.username,
                    user.role,
                    1 if user.is_active else 0,
                    payload["created_at"],
                    payload["updated_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return user

    async def get_user(self, user_id: str) -> AuthUserRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select user_id, username, role, is_active, created_at, updated_at, metadata_json
                from users
                where user_id = ?
                """,
                (user_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return AuthUserRecord.model_validate(
            {
                "user_id": row[0],
                "username": row[1],
                "role": row[2],
                "is_active": bool(row[3]),
                "created_at": row[4],
                "updated_at": row[5],
                "metadata": _json_load(row[6]),
            }
        )

    async def get_user_by_username(self, username: str) -> AuthUserRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select user_id, username, role, is_active, created_at, updated_at, metadata_json
                from users
                where username = ?
                """,
                (username,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return AuthUserRecord.model_validate(
            {
                "user_id": row[0],
                "username": row[1],
                "role": row[2],
                "is_active": bool(row[3]),
                "created_at": row[4],
                "updated_at": row[5],
                "metadata": _json_load(row[6]),
            }
        )

    async def list_users(self) -> list[AuthUserRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select user_id, username, role, is_active, created_at, updated_at, metadata_json
                from users
                order by created_at asc
                """
            )
            rows = await cursor.fetchall()
        return [
            AuthUserRecord.model_validate(
                {
                    "user_id": row[0],
                    "username": row[1],
                    "role": row[2],
                    "is_active": bool(row[3]),
                    "created_at": row[4],
                    "updated_at": row[5],
                    "metadata": _json_load(row[6]),
                }
            )
            for row in rows
        ]

    async def save_api_token(self, token: ApiTokenRecord) -> ApiTokenRecord:
        payload = token.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into api_tokens (
                  token_id, user_id, name, token_hash, created_at, last_used_at, revoked_at, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(token_id) do update set
                  user_id=excluded.user_id,
                  name=excluded.name,
                  token_hash=excluded.token_hash,
                  created_at=excluded.created_at,
                  last_used_at=excluded.last_used_at,
                  revoked_at=excluded.revoked_at,
                  metadata_json=excluded.metadata_json
                """,
                (
                    token.token_id,
                    token.user_id,
                    token.name,
                    token.token_hash,
                    payload["created_at"],
                    payload["last_used_at"],
                    payload["revoked_at"],
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return token

    async def get_api_token_by_hash(self, token_hash: str) -> ApiTokenRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select token_id, user_id, name, token_hash, created_at, last_used_at, revoked_at, metadata_json
                from api_tokens
                where token_hash = ?
                """,
                (token_hash,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return ApiTokenRecord.model_validate(
            {
                "token_id": row[0],
                "user_id": row[1],
                "name": row[2],
                "token_hash": row[3],
                "created_at": row[4],
                "last_used_at": row[5],
                "revoked_at": row[6],
                "metadata": _json_load(row[7]),
            }
        )

    async def list_api_tokens(self, user_id: str) -> list[ApiTokenRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select token_id, user_id, name, token_hash, created_at, last_used_at, revoked_at, metadata_json
                from api_tokens
                where user_id = ?
                order by created_at desc
                """,
                (user_id,),
            )
            rows = await cursor.fetchall()
        return [
            ApiTokenRecord.model_validate(
                {
                    "token_id": row[0],
                    "user_id": row[1],
                    "name": row[2],
                    "token_hash": row[3],
                    "created_at": row[4],
                    "last_used_at": row[5],
                    "revoked_at": row[6],
                    "metadata": _json_load(row[7]),
                }
            )
            for row in rows
        ]

    async def save_orchestration(self, orchestration: OrchestrationRecord) -> OrchestrationRecord:
        payload = orchestration.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into orchestrations (
                  orchestration_id, session_id, input_text, status, created_at, updated_at,
                  final_output, error, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(orchestration_id) do update set
                  session_id=excluded.session_id,
                  input_text=excluded.input_text,
                  status=excluded.status,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  final_output=excluded.final_output,
                  error=excluded.error,
                  metadata_json=excluded.metadata_json
                """,
                (
                    orchestration.orchestration_id,
                    orchestration.session_id,
                    orchestration.input_text,
                    orchestration.status.value,
                    payload["created_at"],
                    payload["updated_at"],
                    orchestration.final_output,
                    orchestration.error,
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return orchestration

    async def get_orchestration(self, orchestration_id: str) -> OrchestrationRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select orchestration_id, session_id, input_text, status, created_at, updated_at,
                       final_output, error, metadata_json
                from orchestrations
                where orchestration_id = ?
                """,
                (orchestration_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return OrchestrationRecord.model_validate(
            {
                "orchestration_id": row[0],
                "session_id": row[1],
                "input_text": row[2],
                "status": row[3],
                "created_at": row[4],
                "updated_at": row[5],
                "final_output": row[6],
                "error": row[7],
                "metadata": _json_load(row[8]),
            }
        )

    async def list_orchestrations(self, session_id: str | None = None) -> list[OrchestrationRecord]:
        query = """
            select orchestration_id, session_id, input_text, status, created_at, updated_at,
                   final_output, error, metadata_json
            from orchestrations
        """
        params: tuple[Any, ...] = ()
        if session_id is not None:
            query += " where session_id = ?"
            params = (session_id,)
        query += " order by created_at desc"
        async with self._connect() as db:
            cursor = await db.execute(query, params)
            rows = await cursor.fetchall()
        return [
            OrchestrationRecord.model_validate(
                {
                    "orchestration_id": row[0],
                    "session_id": row[1],
                    "input_text": row[2],
                    "status": row[3],
                    "created_at": row[4],
                    "updated_at": row[5],
                    "final_output": row[6],
                    "error": row[7],
                    "metadata": _json_load(row[8]),
                }
            )
            for row in rows
        ]

    async def save_agent_task(self, task: AgentTaskRecord) -> AgentTaskRecord:
        payload = task.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into agent_tasks (
                  task_id, orchestration_id, session_id, profile, title, input_text, status, run_id,
                  created_at, updated_at, depends_on_json, result_summary, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(task_id) do update set
                  orchestration_id=excluded.orchestration_id,
                  session_id=excluded.session_id,
                  profile=excluded.profile,
                  title=excluded.title,
                  input_text=excluded.input_text,
                  status=excluded.status,
                  run_id=excluded.run_id,
                  created_at=excluded.created_at,
                  updated_at=excluded.updated_at,
                  depends_on_json=excluded.depends_on_json,
                  result_summary=excluded.result_summary,
                  metadata_json=excluded.metadata_json
                """,
                (
                    task.task_id,
                    task.orchestration_id,
                    task.session_id,
                    task.profile.value,
                    task.title,
                    task.input_text,
                    task.status.value,
                    task.run_id,
                    payload["created_at"],
                    payload["updated_at"],
                    _json_dump(payload["depends_on"]),
                    task.result_summary,
                    _json_dump(payload["metadata"]),
                ),
            )
            await db.commit()
        return task

    async def get_agent_task(self, task_id: str) -> AgentTaskRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select task_id, orchestration_id, session_id, profile, title, input_text, status, run_id,
                       created_at, updated_at, depends_on_json, result_summary, metadata_json
                from agent_tasks
                where task_id = ?
                """,
                (task_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return AgentTaskRecord.model_validate(
            {
                "task_id": row[0],
                "orchestration_id": row[1],
                "session_id": row[2],
                "profile": row[3],
                "title": row[4],
                "input_text": row[5],
                "status": row[6],
                "run_id": row[7],
                "created_at": row[8],
                "updated_at": row[9],
                "depends_on": _json_load(row[10]),
                "result_summary": row[11],
                "metadata": _json_load(row[12]),
            }
        )

    async def list_agent_tasks(self, orchestration_id: str) -> list[AgentTaskRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select task_id, orchestration_id, session_id, profile, title, input_text, status, run_id,
                       created_at, updated_at, depends_on_json, result_summary, metadata_json
                from agent_tasks
                where orchestration_id = ?
                order by created_at asc
                """,
                (orchestration_id,),
            )
            rows = await cursor.fetchall()
        return [
            AgentTaskRecord.model_validate(
                {
                    "task_id": row[0],
                    "orchestration_id": row[1],
                    "session_id": row[2],
                    "profile": row[3],
                    "title": row[4],
                    "input_text": row[5],
                    "status": row[6],
                    "run_id": row[7],
                    "created_at": row[8],
                    "updated_at": row[9],
                    "depends_on": _json_load(row[10]),
                    "result_summary": row[11],
                    "metadata": _json_load(row[12]),
                }
            )
            for row in rows
        ]

    async def append_orchestration_event(
        self,
        event: OrchestrationEventRecord,
    ) -> OrchestrationEventRecord:
        payload = event.model_dump(mode="json")
        async with self._connect() as db:
            await db.execute(
                """
                insert into orchestration_events (
                  event_id, orchestration_id, session_id, event_type, payload_json, created_at
                ) values (?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.orchestration_id,
                    event.session_id,
                    event.event_type.value,
                    _json_dump(payload["payload"]),
                    payload["created_at"],
                ),
            )
            await db.commit()
        return event

    async def list_orchestration_events(
        self,
        orchestration_id: str,
    ) -> list[OrchestrationEventRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                """
                select event_id, orchestration_id, session_id, event_type, payload_json, created_at
                from orchestration_events
                where orchestration_id = ?
                order by created_at asc
                """,
                (orchestration_id,),
            )
            rows = await cursor.fetchall()
        return [
            OrchestrationEventRecord.model_validate(
                {
                    "event_id": row[0],
                    "orchestration_id": row[1],
                    "session_id": row[2],
                    "event_type": row[3],
                    "payload": _json_load(row[4]),
                    "created_at": row[5],
                }
            )
            for row in rows
        ]

    def _initialize_schema(self) -> None:
        with sqlite3.connect(self.database_path) as db:
            db.executescript(
                """
                pragma journal_mode = wal;
                create table if not exists sessions (
                  session_id text primary key,
                  created_at text not null,
                  metadata_json text not null
                );
                create table if not exists runs (
                  run_id text primary key,
                  session_id text not null,
                  status text not null,
                  mode text not null,
                  created_at text not null,
                  updated_at text not null,
                  input_text text not null,
                  final_output text,
                  error text,
                  context_version integer not null default 0,
                  metadata_json text not null
                );
                create index if not exists idx_runs_session_created_at on runs(session_id, created_at desc);
                create table if not exists events (
                  event_id text primary key,
                  run_id text not null,
                  session_id text not null,
                  event_type text not null,
                  payload_json text not null,
                  created_at text not null
                );
                create index if not exists idx_events_run_created_at on events(run_id, created_at asc);
                create table if not exists audits (
                  audit_id text primary key,
                  run_id text not null,
                  prompt_hash text not null,
                  tool_name text not null,
                  tool_args_hash text not null,
                  evidence_refs_json text not null,
                  policy_result text not null,
                  classifier_score real,
                  final_decision text not null,
                  mode text not null,
                  operator text not null,
                  created_at text not null
                );
                create index if not exists idx_audits_run_created_at on audits(run_id, created_at asc);
                create table if not exists checkpoints (
                  run_id text primary key,
                  state_json text not null,
                  messages_json text not null,
                  pending_tool_calls_json text not null,
                  last_prompt_hash text
                );
                create table if not exists approvals (
                  run_id text primary key,
                  approval_json text not null
                );
                create table if not exists uploaded_files (
                  file_id text primary key,
                  session_id text,
                  name text not null,
                  content_type text not null,
                  size integer not null,
                  storage_handle text not null,
                  created_at text not null,
                  metadata_json text not null
                );
                create table if not exists edits (
                  edit_id text primary key,
                  session_id text,
                  run_id text,
                  path text not null,
                  reason text,
                  status text not null,
                  created_at text not null,
                  updated_at text not null,
                  diff_text text not null,
                  original_handle text not null,
                  preview_handle text not null,
                  metadata_json text not null
                );
                create index if not exists idx_edits_session_created_at on edits(session_id, created_at desc);
                create table if not exists run_plans (
                  plan_id text primary key,
                  run_id text not null unique,
                  session_id text not null,
                  title text not null,
                  summary text not null,
                  status text not null,
                  confirmed integer not null default 0,
                  executed_run_id text,
                  source_message text not null,
                  created_at text not null,
                  updated_at text not null,
                  metadata_json text not null
                );
                create table if not exists plan_steps (
                  step_id text primary key,
                  plan_id text not null,
                  sequence_no integer not null,
                  title text not null,
                  description text not null,
                  status text not null,
                  depends_on_json text not null,
                  metadata_json text not null
                );
                create index if not exists idx_plan_steps_plan_sequence on plan_steps(plan_id, sequence_no asc);
                create table if not exists run_metrics (
                  run_id text primary key,
                  session_id text not null,
                  status text not null,
                  iterations integer not null default 0,
                  tool_calls integer not null default 0,
                  write_calls integer not null default 0,
                  input_tokens integer not null default 0,
                  output_tokens integer not null default 0,
                  cached_tokens integer not null default 0,
                  prompt_cache_hits integer not null default 0,
                  prompt_cache_misses integer not null default 0,
                  tool_contract_cache_writes integer not null default 0,
                  model_latency_ms integer not null default 0,
                  tool_latency_ms integer not null default 0,
                  wall_clock_ms integer not null default 0,
                  compaction_count integer not null default 0,
                  memory_pointer_count integer not null default 0,
                  estimated_cost_usd real not null default 0,
                  budget_alert_triggered integer not null default 0,
                  budget_alerts_json text not null default '[]',
                  budget_exhausted integer not null default 0,
                  created_at text not null,
                  updated_at text not null,
                  metadata_json text not null
                );
                create index if not exists idx_run_metrics_session_created_at
                  on run_metrics(session_id, created_at desc);
                create table if not exists budget_policies (
                  policy_id text primary key,
                  scope text not null,
                  scope_id text,
                  cost_alert_usd real,
                  token_alert_ratio real,
                  wall_clock_alert_ratio real,
                  created_at text not null,
                  updated_at text not null,
                  metadata_json text not null
                );
                create table if not exists cost_reports (
                  report_id text primary key,
                  session_id text,
                  total_runs integer not null,
                  total_estimated_cost_usd real not null default 0,
                  created_at text not null,
                  metadata_json text not null
                );
                create table if not exists test_runs (
                  test_run_id text primary key,
                  session_id text,
                  run_id text,
                  framework text not null,
                  command text not null,
                  target text,
                  coverage_requested integer not null default 0,
                  coverage_pct real,
                  status text not null,
                  success integer,
                  exit_code integer,
                  summary text not null,
                  raw_output_handle text,
                  created_at text not null,
                  updated_at text not null,
                  metadata_json text not null
                );
                create index if not exists idx_test_runs_session_created_at
                  on test_runs(session_id, created_at desc);
                create index if not exists idx_test_runs_run_created_at
                  on test_runs(run_id, created_at desc);
                create table if not exists orchestrations (
                  orchestration_id text primary key,
                  session_id text not null,
                  input_text text not null,
                  status text not null,
                  created_at text not null,
                  updated_at text not null,
                  final_output text,
                  error text,
                  metadata_json text not null
                );
                create index if not exists idx_orchestrations_session_created_at
                  on orchestrations(session_id, created_at desc);
                create table if not exists agent_tasks (
                  task_id text primary key,
                  orchestration_id text not null,
                  session_id text not null,
                  profile text not null,
                  title text not null,
                  input_text text not null,
                  status text not null,
                  run_id text,
                  created_at text not null,
                  updated_at text not null,
                  depends_on_json text not null,
                  result_summary text,
                  metadata_json text not null
                );
                create index if not exists idx_agent_tasks_orchestration_created_at
                  on agent_tasks(orchestration_id, created_at asc);
                create table if not exists orchestration_events (
                  event_id text primary key,
                  orchestration_id text not null,
                  session_id text not null,
                  event_type text not null,
                  payload_json text not null,
                  created_at text not null
                );
                create index if not exists idx_orchestration_events_created_at
                  on orchestration_events(orchestration_id, created_at asc);
                create table if not exists mcp_servers (
                  server_id text primary key,
                  name text not null,
                  transport text not null,
                  command text,
                  args_json text not null,
                  url text,
                  status text not null,
                  trusted integer not null default 0,
                  local_allowlisted integer not null default 0,
                  created_at text not null,
                  updated_at text not null,
                  metadata_json text not null
                );
                create index if not exists idx_mcp_servers_created_at
                  on mcp_servers(created_at desc);
                create table if not exists mcp_tools (
                  tool_id text primary key,
                  server_id text not null,
                  name text not null,
                  description text not null,
                  input_schema_json text not null,
                  requires_approval integer not null default 1,
                  enabled integer not null default 1,
                  created_at text not null,
                  updated_at text not null,
                  metadata_json text not null
                );
                create index if not exists idx_mcp_tools_server_created_at
                  on mcp_tools(server_id, created_at asc);
                create table if not exists plugins (
                  plugin_id text primary key,
                  name text not null,
                  source text not null,
                  version text not null,
                  manifest_path text,
                  remote_url text,
                  entrypoint text,
                  status text not null,
                  trusted integer not null default 0,
                  enabled integer not null default 0,
                  local_allowlisted integer not null default 0,
                  created_at text not null,
                  updated_at text not null,
                  metadata_json text not null
                );
                create index if not exists idx_plugins_created_at
                  on plugins(created_at desc);
                create table if not exists plugin_installs (
                  install_id text primary key,
                  plugin_id text not null,
                  source text not null,
                  installed_at text not null,
                  metadata_json text not null
                );
                create index if not exists idx_plugin_installs_plugin_installed_at
                  on plugin_installs(plugin_id, installed_at desc);
                create table if not exists plugin_permissions (
                  permission_id text primary key,
                  plugin_id text not null,
                  permission text not null,
                  granted integer not null default 0,
                  created_at text not null,
                  updated_at text not null,
                  metadata_json text not null
                );
                create index if not exists idx_plugin_permissions_plugin_created_at
                  on plugin_permissions(plugin_id, created_at asc);
                create table if not exists image_analyses (
                  analysis_id text primary key,
                  file_id text not null,
                  session_id text,
                  mode text not null,
                  summary text not null,
                  text text,
                  created_at text not null,
                  metadata_json text not null
                );
                create index if not exists idx_image_analyses_file_created_at
                  on image_analyses(file_id, created_at desc);
                create table if not exists users (
                  user_id text primary key,
                  username text not null unique,
                  role text not null,
                  is_active integer not null default 1,
                  created_at text not null,
                  updated_at text not null,
                  metadata_json text not null
                );
                create table if not exists api_tokens (
                  token_id text primary key,
                  user_id text not null,
                  name text not null,
                  token_hash text not null unique,
                  created_at text not null,
                  last_used_at text,
                  revoked_at text,
                  metadata_json text not null
                );
                create index if not exists idx_api_tokens_user_created_at
                  on api_tokens(user_id, created_at desc);
                """
            )
            _ensure_sqlite_column(db, "run_metrics", "estimated_cost_usd", "real not null default 0")
            _ensure_sqlite_column(db, "run_metrics", "budget_alert_triggered", "integer not null default 0")
            _ensure_sqlite_column(db, "run_metrics", "budget_alerts_json", "text not null default '[]'")

    async def _archive_event(self, event: EventRecord) -> None:
        session_dir = self.history_root / event.session_id
        session_dir.mkdir(parents=True, exist_ok=True)
        path = session_dir / f"{event.run_id}.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event.model_dump(mode="json"), ensure_ascii=False))
            handle.write("\n")

    def _connect(self) -> aiosqlite.Connection:
        return aiosqlite.connect(self.database_path)


class HybridRuntimeStore(_EventStreamingMixin):
    def __init__(
        self,
        *,
        primary: SqliteRuntimeStore,
        mirror: InMemoryRuntimeStore,
    ) -> None:
        super().__init__()
        self.primary = primary
        self.mirror = mirror
        self.database_path = primary.database_path

    async def save_session(self, session: SessionRecord) -> SessionRecord:
        await self.primary.save_session(session)
        await self.mirror.save_session(session)
        return session

    async def get_session(self, session_id: str) -> SessionRecord | None:
        session = await self.primary.get_session(session_id)
        if session is not None:
            return session
        return await self.mirror.get_session(session_id)

    async def list_sessions(self) -> list[SessionRecord]:
        sessions = await self.primary.list_sessions()
        if sessions:
            return sessions
        return await self.mirror.list_sessions()

    async def delete_session(self, session_id: str) -> None:
        await self.primary.delete_session(session_id)
        await self.mirror.delete_session(session_id)

    async def save_run(self, run: RunRecord) -> RunRecord:
        await self.primary.save_run(run)
        await self.mirror.save_run(run)
        return run

    async def get_run(self, run_id: str) -> RunRecord | None:
        run = await self.primary.get_run(run_id)
        if run is not None:
            return run
        return await self.mirror.get_run(run_id)

    async def list_runs(self, session_id: str | None = None) -> list[RunRecord]:
        runs = await self.primary.list_runs(session_id=session_id)
        if runs:
            return runs
        return await self.mirror.list_runs(session_id=session_id)

    async def append_event(self, event: EventRecord) -> EventRecord:
        await self.primary.append_event(event)
        await self.mirror.append_event(event)
        await self._publish_event(event)
        return event

    async def list_events(self, run_id: str) -> list[EventRecord]:
        events = await self.primary.list_events(run_id)
        if events:
            return events
        return await self.mirror.list_events(run_id)

    async def append_audit(self, audit: AuditEvent) -> AuditEvent:
        await self.primary.append_audit(audit)
        await self.mirror.append_audit(audit)
        return audit

    async def list_audits(self, run_id: str | None = None) -> list[AuditEvent]:
        audits = await self.primary.list_audits(run_id)
        if audits:
            return audits
        return await self.mirror.list_audits(run_id)

    async def get_audit(self, audit_id: str) -> AuditEvent | None:
        audit = await self.primary.get_audit(audit_id)
        if audit is not None:
            return audit
        return await self.mirror.get_audit(audit_id)

    async def save_checkpoint(self, run_id: str, checkpoint: RunCheckpoint) -> None:
        await self.primary.save_checkpoint(run_id, checkpoint)
        await self.mirror.save_checkpoint(run_id, checkpoint)

    async def get_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        checkpoint = await self.primary.get_checkpoint(run_id)
        if checkpoint is not None:
            return checkpoint
        return await self.mirror.get_checkpoint(run_id)

    async def delete_checkpoint(self, run_id: str) -> None:
        await self.primary.delete_checkpoint(run_id)
        await self.mirror.delete_checkpoint(run_id)

    async def save_approval(self, run_id: str, approval: dict[str, Any]) -> None:
        await self.primary.save_approval(run_id, approval)
        await self.mirror.save_approval(run_id, approval)

    async def get_approval(self, run_id: str) -> dict[str, Any] | None:
        approval = await self.primary.get_approval(run_id)
        if approval is not None:
            return approval
        return await self.mirror.get_approval(run_id)

    async def save_file(self, file_record: UploadedFileRecord) -> UploadedFileRecord:
        await self.primary.save_file(file_record)
        await self.mirror.save_file(file_record)
        return file_record

    async def get_file(self, file_id: str) -> UploadedFileRecord | None:
        file_record = await self.primary.get_file(file_id)
        if file_record is not None:
            return file_record
        return await self.mirror.get_file(file_id)

    async def list_files(self, session_id: str | None = None) -> list[UploadedFileRecord]:
        records = await self.primary.list_files(session_id=session_id)
        if records:
            return records
        return await self.mirror.list_files(session_id=session_id)

    async def save_edit(self, edit_record: EditOperationRecord) -> EditOperationRecord:
        await self.primary.save_edit(edit_record)
        await self.mirror.save_edit(edit_record)
        return edit_record

    async def get_edit(self, edit_id: str) -> EditOperationRecord | None:
        edit_record = await self.primary.get_edit(edit_id)
        if edit_record is not None:
            return edit_record
        return await self.mirror.get_edit(edit_id)

    async def save_plan(self, plan: PlanArtifact) -> PlanArtifact:
        await self.primary.save_plan(plan)
        await self.mirror.save_plan(plan)
        return plan

    async def get_plan(self, run_id: str) -> PlanArtifact | None:
        plan = await self.primary.get_plan(run_id)
        if plan is not None:
            return plan
        return await self.mirror.get_plan(run_id)

    async def save_run_metrics(self, metrics: RunMetricsRecord) -> RunMetricsRecord:
        await self.primary.save_run_metrics(metrics)
        await self.mirror.save_run_metrics(metrics)
        return metrics

    async def get_run_metrics(self, run_id: str) -> RunMetricsRecord | None:
        metrics = await self.primary.get_run_metrics(run_id)
        if metrics is not None:
            return metrics
        return await self.mirror.get_run_metrics(run_id)

    async def list_run_metrics(self, session_id: str | None = None) -> list[RunMetricsRecord]:
        metrics = await self.primary.list_run_metrics(session_id=session_id)
        if metrics:
            return metrics
        return await self.mirror.list_run_metrics(session_id=session_id)

    async def save_test_run(self, test_run: TestRunRecord) -> TestRunRecord:
        await self.primary.save_test_run(test_run)
        await self.mirror.save_test_run(test_run)
        return test_run

    async def get_test_run(self, test_run_id: str) -> TestRunRecord | None:
        record = await self.primary.get_test_run(test_run_id)
        if record is not None:
            return record
        return await self.mirror.get_test_run(test_run_id)

    async def list_test_runs(
        self,
        session_id: str | None = None,
        run_id: str | None = None,
    ) -> list[TestRunRecord]:
        items = await self.primary.list_test_runs(session_id=session_id, run_id=run_id)
        if items:
            return items
        return await self.mirror.list_test_runs(session_id=session_id, run_id=run_id)

    async def save_mcp_server(self, server: McpServerRecord) -> McpServerRecord:
        await self.primary.save_mcp_server(server)
        await self.mirror.save_mcp_server(server)
        return server

    async def get_mcp_server(self, server_id: str) -> McpServerRecord | None:
        server = await self.primary.get_mcp_server(server_id)
        if server is not None:
            return server
        return await self.mirror.get_mcp_server(server_id)

    async def list_mcp_servers(self) -> list[McpServerRecord]:
        items = await self.primary.list_mcp_servers()
        if items:
            return items
        return await self.mirror.list_mcp_servers()

    async def delete_mcp_server(self, server_id: str) -> None:
        await self.primary.delete_mcp_server(server_id)
        await self.mirror.delete_mcp_server(server_id)

    async def save_mcp_tool(self, tool: McpToolRecord) -> McpToolRecord:
        await self.primary.save_mcp_tool(tool)
        await self.mirror.save_mcp_tool(tool)
        return tool

    async def list_mcp_tools(self, server_id: str) -> list[McpToolRecord]:
        items = await self.primary.list_mcp_tools(server_id)
        if items:
            return items
        return await self.mirror.list_mcp_tools(server_id)

    async def delete_mcp_tools(self, server_id: str) -> None:
        await self.primary.delete_mcp_tools(server_id)
        await self.mirror.delete_mcp_tools(server_id)

    async def save_plugin(self, plugin: PluginRecord) -> PluginRecord:
        await self.primary.save_plugin(plugin)
        await self.mirror.save_plugin(plugin)
        return plugin

    async def get_plugin(self, plugin_id: str) -> PluginRecord | None:
        plugin = await self.primary.get_plugin(plugin_id)
        if plugin is not None:
            return plugin
        return await self.mirror.get_plugin(plugin_id)

    async def list_plugins(self) -> list[PluginRecord]:
        items = await self.primary.list_plugins()
        if items:
            return items
        return await self.mirror.list_plugins()

    async def save_plugin_install(self, install: PluginInstallRecord) -> PluginInstallRecord:
        await self.primary.save_plugin_install(install)
        await self.mirror.save_plugin_install(install)
        return install

    async def list_plugin_installs(self, plugin_id: str) -> list[PluginInstallRecord]:
        items = await self.primary.list_plugin_installs(plugin_id)
        if items:
            return items
        return await self.mirror.list_plugin_installs(plugin_id)

    async def save_plugin_permission(self, permission: PluginPermissionRecord) -> PluginPermissionRecord:
        await self.primary.save_plugin_permission(permission)
        await self.mirror.save_plugin_permission(permission)
        return permission

    async def list_plugin_permissions(self, plugin_id: str) -> list[PluginPermissionRecord]:
        items = await self.primary.list_plugin_permissions(plugin_id)
        if items:
            return items
        return await self.mirror.list_plugin_permissions(plugin_id)

    async def delete_plugin_permissions(self, plugin_id: str) -> None:
        await self.primary.delete_plugin_permissions(plugin_id)
        await self.mirror.delete_plugin_permissions(plugin_id)

    async def save_image_analysis(self, record: ImageAnalysisRecord) -> ImageAnalysisRecord:
        await self.primary.save_image_analysis(record)
        await self.mirror.save_image_analysis(record)
        return record

    async def list_image_analyses(self, file_id: str) -> list[ImageAnalysisRecord]:
        items = await self.primary.list_image_analyses(file_id)
        if items:
            return items
        return await self.mirror.list_image_analyses(file_id)

    async def save_user(self, user: AuthUserRecord) -> AuthUserRecord:
        await self.primary.save_user(user)
        await self.mirror.save_user(user)
        return user

    async def get_user(self, user_id: str) -> AuthUserRecord | None:
        user = await self.primary.get_user(user_id)
        if user is not None:
            return user
        return await self.mirror.get_user(user_id)

    async def get_user_by_username(self, username: str) -> AuthUserRecord | None:
        user = await self.primary.get_user_by_username(username)
        if user is not None:
            return user
        return await self.mirror.get_user_by_username(username)

    async def list_users(self) -> list[AuthUserRecord]:
        items = await self.primary.list_users()
        if items:
            return items
        return await self.mirror.list_users()

    async def save_api_token(self, token: ApiTokenRecord) -> ApiTokenRecord:
        await self.primary.save_api_token(token)
        await self.mirror.save_api_token(token)
        return token

    async def get_api_token_by_hash(self, token_hash: str) -> ApiTokenRecord | None:
        token = await self.primary.get_api_token_by_hash(token_hash)
        if token is not None:
            return token
        return await self.mirror.get_api_token_by_hash(token_hash)

    async def list_api_tokens(self, user_id: str) -> list[ApiTokenRecord]:
        items = await self.primary.list_api_tokens(user_id)
        if items:
            return items
        return await self.mirror.list_api_tokens(user_id)

    async def save_orchestration(self, orchestration: OrchestrationRecord) -> OrchestrationRecord:
        await self.primary.save_orchestration(orchestration)
        await self.mirror.save_orchestration(orchestration)
        return orchestration

    async def get_orchestration(self, orchestration_id: str) -> OrchestrationRecord | None:
        orchestration = await self.primary.get_orchestration(orchestration_id)
        if orchestration is not None:
            return orchestration
        return await self.mirror.get_orchestration(orchestration_id)

    async def list_orchestrations(self, session_id: str | None = None) -> list[OrchestrationRecord]:
        items = await self.primary.list_orchestrations(session_id=session_id)
        if items:
            return items
        return await self.mirror.list_orchestrations(session_id=session_id)

    async def save_agent_task(self, task: AgentTaskRecord) -> AgentTaskRecord:
        await self.primary.save_agent_task(task)
        await self.mirror.save_agent_task(task)
        return task

    async def get_agent_task(self, task_id: str) -> AgentTaskRecord | None:
        task = await self.primary.get_agent_task(task_id)
        if task is not None:
            return task
        return await self.mirror.get_agent_task(task_id)

    async def list_agent_tasks(self, orchestration_id: str) -> list[AgentTaskRecord]:
        items = await self.primary.list_agent_tasks(orchestration_id)
        if items:
            return items
        return await self.mirror.list_agent_tasks(orchestration_id)

    async def append_orchestration_event(
        self,
        event: OrchestrationEventRecord,
    ) -> OrchestrationEventRecord:
        await self.primary.append_orchestration_event(event)
        await self.mirror.append_orchestration_event(event)
        return event

    async def list_orchestration_events(
        self,
        orchestration_id: str,
    ) -> list[OrchestrationEventRecord]:
        items = await self.primary.list_orchestration_events(orchestration_id)
        if items:
            return items
        return await self.mirror.list_orchestration_events(orchestration_id)


def build_runtime_store(settings: Settings) -> RuntimeStore:
    backend = settings.runtime_store_backend.lower().strip()
    if backend == "sqlite":
        return SqliteRuntimeStore(
            database_url=settings.database_url,
            history_root=settings.memory_root / "history",
        )
    if backend == "hybrid":
        primary = SqliteRuntimeStore(
            database_url=settings.database_url,
            history_root=settings.memory_root / "history",
        )
        mirror = InMemoryRuntimeStore(
            history_root=settings.memory_root / "history",
            archive_events=False,
        )
        return HybridRuntimeStore(primary=primary, mirror=mirror)
    return InMemoryRuntimeStore(history_root=settings.memory_root / "history")


def _sqlite_path_from_url(database_url: str) -> Path:
    prefixes = ("sqlite+aiosqlite:///", "sqlite:///")
    for prefix in prefixes:
        if database_url.startswith(prefix):
            return Path(database_url[len(prefix) :])
    raise ValueError(f"unsupported sqlite database_url: {database_url}")


def _run_from_row(row: tuple[Any, ...]) -> RunRecord:
    return RunRecord.model_validate(
        {
            "run_id": row[0],
            "session_id": row[1],
            "status": row[2],
            "mode": row[3],
            "created_at": row[4],
            "updated_at": row[5],
            "input_text": row[6],
            "final_output": row[7],
            "error": row[8],
            "context_version": row[9],
            "metadata": _json_load(row[10]),
        }
    )


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _json_load(value: str | None) -> Any:
    if value in (None, ""):
        return {}
    return json.loads(value)


def _ensure_sqlite_column(db: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    rows = db.execute(f"pragma table_info({table})").fetchall()
    existing = {row[1] for row in rows}
    if column in existing:
        return
    db.execute(f"alter table {table} add column {column} {definition}")
