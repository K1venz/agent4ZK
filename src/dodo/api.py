from __future__ import annotations

import asyncio
import json
from uuid import uuid4
from typing import AsyncIterator
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from dodo.agents.orchestrator import OrchestrationNotFoundError, OrchestrationServiceError
from dodo.auth.service import AuthPermissionError, AuthServiceError
from dodo.auth.sso import SsoServiceError
from dodo.config.service import ConfigServiceError, EnvServiceError
from dodo.core.container import AppContainer
from dodo.core.types import (
    AgentProfile,
    ComposerIntents,
    EventRecord,
    EventType,
    McpServerTransport,
    OrchestrationInput,
    OrchestrationTaskInput,
    PluginSource,
    RunInput,
    RunMode,
    RunStatus,
    UploadedFileRecord,
)
from dodo.editing.service import EditConflictError, EditNotFoundError, EditOperationError, EditPreviewInput
from dodo.git.service import GitNotRepositoryError, GitOperationError
from dodo.image.service import ImageServiceError
from dodo.mcp import McpServerNotFoundError, McpServiceError
from dodo.plan.service import PlanNotFoundError, PlanServiceError
from dodo.plugins import PluginManagerError, PluginNotFoundError
from dodo.testing.service import (
    TestFrameworkNotDetectedError,
    TestRunNotFoundError,
    TestServiceError,
)


class CreateSessionRequest(BaseModel):
    metadata: dict = Field(default_factory=dict)


class CreateRunRequest(BaseModel):
    session_id: str
    input_text: str
    mode: RunMode = RunMode.AUTO
    composer_intents: ComposerIntents = Field(default_factory=ComposerIntents)
    attachment_ids: list[str] = Field(default_factory=list)
    confirm_plan: bool = False
    max_thinking_length: int = 0


class ApproveRunRequest(BaseModel):
    approved: bool = True
    operator: str = "user"


class MemorySearchRequest(BaseModel):
    query: str


class CreateGitBranchRequest(BaseModel):
    name: str
    checkout: bool = True


class GitCheckoutRequest(BaseModel):
    ref: str


class GitCommitRequest(BaseModel):
    message: str
    add_all: bool = True
    paths: list[str] = Field(default_factory=list)


class EditPreviewRequest(BaseModel):
    session_id: str | None = None
    run_id: str | None = None
    path: str
    reason: str | None = None
    old_text: str | None = None
    new_text: str | None = None
    content: str | None = None
    replace_all: bool = False
    append: bool = False


class EditCommitRequest(BaseModel):
    edit_id: str


class ProjectConfigRequest(BaseModel):
    payload: dict[str, object] = Field(default_factory=dict)


class EnvSetRequest(BaseModel):
    key: str
    value: str
    sensitive: bool | None = None


class EnvUpdateRequest(BaseModel):
    value: str
    sensitive: bool | None = None


class UpdatePlanRequest(BaseModel):
    title: str | None = None
    summary: str | None = None
    steps: list[dict[str, object]] | None = None
    confirmed: bool | None = None


class ExecutePlanRequest(BaseModel):
    operator: str = "user"


class ExportAuditsRequest(BaseModel):
    run_id: str | None = None
    format: Literal["jsonl", "json"] = "jsonl"


class CreateTestRunRequest(BaseModel):
    session_id: str | None = None
    run_id: str | None = None
    target: str | None = None
    coverage: bool = False


class OrchestrationTaskRequest(BaseModel):
    profile: AgentProfile
    title: str | None = None
    input_text: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    metadata: dict[str, object] = Field(default_factory=dict)


class CreateOrchestrationRequest(BaseModel):
    session_id: str
    input_text: str
    tasks: list[OrchestrationTaskRequest] = Field(default_factory=list)
    max_parallel_agents: int | None = Field(default=None, ge=1)
    continue_on_failure: bool = False
    metadata: dict[str, object] = Field(default_factory=dict)


class OrchestrationActionRequest(BaseModel):
    operator: str = "user"


class McpDeclaredToolRequest(BaseModel):
    name: str
    description: str = ""
    input_schema: dict[str, object] = Field(default_factory=dict)
    requires_approval: bool = True
    metadata: dict[str, object] = Field(default_factory=dict)


class CreateMcpServerRequest(BaseModel):
    name: str
    transport: McpServerTransport
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    metadata: dict[str, object] = Field(default_factory=dict)
    declared_tools: list[McpDeclaredToolRequest] = Field(default_factory=list)


class TrustMcpServerRequest(BaseModel):
    trusted: bool = True
    operator: str = "user"
    scopes: list[str] = Field(default_factory=list)


class CreatePluginRequest(BaseModel):
    source: PluginSource
    manifest_path: str | None = None
    remote_url: str | None = None
    name: str | None = None
    version: str | None = None
    entrypoint: str | None = None
    permissions: list[str] = Field(default_factory=list)
    metadata: dict[str, object] = Field(default_factory=dict)


class EnablePluginRequest(BaseModel):
    enabled: bool = True
    operator: str = "user"
    granted_permissions: list[str] = Field(default_factory=list)


class SearchRequest(BaseModel):
    query: str
    limit: int | None = Field(default=None, ge=1)
    include_history: bool = True


class SearchIndexRequest(BaseModel):
    limit_files: int | None = Field(default=None, ge=1)


class BootstrapUserRequest(BaseModel):
    username: str
    role: str = "admin"


class CreateApiTokenRequest(BaseModel):
    user_id: str
    name: str


class UpdatePreferencesRequest(BaseModel):
    payload: dict[str, object] = Field(default_factory=dict)
    workspace_scope: str | None = None


def create_app(container: AppContainer | None = None) -> FastAPI:
    app = FastAPI(title="Dodo API", version="0.1.0")
    app.state.container = container or AppContainer()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def get_container() -> AppContainer:
        return app.state.container

    async def get_actor(
        request: Request,
        container: AppContainer = Depends(get_container),
    ):
        return await container.auth_service.resolve_actor(request)

    def require_permission(permission: str):
        async def _dependency(
            request: Request,
            container: AppContainer = Depends(get_container),
        ):
            try:
                return await container.auth_service.require_permission(request, permission)
            except AuthPermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

        return _dependency

    @app.middleware("http")
    async def observability_middleware(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid4().hex
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
        if app.state.container.settings.observability_enabled:
            app.state.container.observability_service.record_http(
                request.method,
                request.url.path,
                response.status_code,
            )
        return response

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics")
    async def metrics(container: AppContainer = Depends(get_container)):
        return StreamingResponse(
            iter([await container.observability_service.render_metrics()]),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/v1/system/status")
    async def system_status(container: AppContainer = Depends(get_container)):
        status_payload = await container.sandbox_service.status()
        return {
            **status_payload,
            "runtime_store_backend": container.settings.runtime_store_backend,
            "model_provider": container.settings.model_provider,
            "pgvector_configured": bool(container.settings.search_pgvector_dsn),
            "observability_enabled": container.settings.observability_enabled,
        }

    @app.post("/v1/sessions")
    async def create_session(
        body: CreateSessionRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.run_service.create_session(metadata=body.metadata)

    @app.get("/v1/sessions")
    async def list_sessions(container: AppContainer = Depends(get_container)):
        return await container.run_service.list_sessions()

    @app.delete("/v1/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_session(
        session_id: str,
        container: AppContainer = Depends(get_container),
    ):
        await container.run_service.delete_session(session_id)

    @app.get("/v1/sessions/{session_id}/runs")
    async def list_session_runs(
        session_id: str,
        container: AppContainer = Depends(get_container),
    ):
        return await container.run_service.list_runs(session_id)

    @app.get("/v1/mcp/servers")
    async def list_mcp_servers(
        _actor=Depends(require_permission("mcp.read")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.mcp_service.list_servers()

    @app.post("/v1/mcp/servers", status_code=status.HTTP_201_CREATED)
    async def create_mcp_server(
        body: CreateMcpServerRequest,
        _actor=Depends(require_permission("mcp.write")),
        container: AppContainer = Depends(get_container),
    ):
        metadata = dict(body.metadata)
        metadata["declared_tools"] = [
            item.model_dump(mode="json") for item in body.declared_tools
        ]
        return await container.mcp_service.register_server(
            name=body.name,
            transport=body.transport,
            command=body.command,
            args=body.args,
            url=body.url,
            metadata=metadata,
            declared_tools=[item.model_dump(mode="json") for item in body.declared_tools],
        )

    @app.get("/v1/mcp/servers/{server_id}")
    async def get_mcp_server(
        server_id: str,
        _actor=Depends(require_permission("mcp.read")),
        container: AppContainer = Depends(get_container),
    ):
        envelope = await container.mcp_service.get_server(server_id)
        if envelope is None:
            raise HTTPException(status_code=404, detail="MCP server not found.")
        return envelope

    @app.post("/v1/mcp/servers/{server_id}/reload")
    async def reload_mcp_server(
        server_id: str,
        _actor=Depends(require_permission("mcp.write")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.mcp_service.reload_server(server_id)

    @app.post("/v1/mcp/servers/{server_id}/trust")
    async def trust_mcp_server(
        server_id: str,
        body: TrustMcpServerRequest,
        _actor=Depends(require_permission("mcp.write")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.mcp_service.trust_server(
            server_id,
            trusted=body.trusted,
            operator=body.operator,
            scopes=body.scopes,
        )

    @app.delete("/v1/mcp/servers/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_mcp_server(
        server_id: str,
        _actor=Depends(require_permission("mcp.write")),
        container: AppContainer = Depends(get_container),
    ):
        await container.mcp_service.delete_server(server_id)
        return None

    @app.get("/v1/plugins")
    async def list_plugins(
        discover: bool = Query(default=True),
        _actor=Depends(require_permission("plugins.read")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.plugin_manager.list_plugins(discover=discover)

    @app.post("/v1/plugins", status_code=status.HTTP_201_CREATED)
    async def create_plugin(
        body: CreatePluginRequest,
        _actor=Depends(require_permission("plugins.write")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.plugin_manager.register_plugin(
            source=body.source,
            manifest_path=body.manifest_path,
            remote_url=body.remote_url,
            name=body.name,
            version=body.version,
            entrypoint=body.entrypoint,
            permissions=body.permissions,
            metadata=dict(body.metadata),
        )

    @app.get("/v1/plugins/{plugin_id}")
    async def get_plugin(
        plugin_id: str,
        _actor=Depends(require_permission("plugins.read")),
        container: AppContainer = Depends(get_container),
    ):
        envelope = await container.plugin_manager.get_plugin(plugin_id)
        if envelope is None:
            raise HTTPException(status_code=404, detail="Plugin not found.")
        return envelope

    @app.post("/v1/plugins/{plugin_id}/enable")
    async def enable_plugin(
        plugin_id: str,
        body: EnablePluginRequest,
        _actor=Depends(require_permission("plugins.write")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.plugin_manager.enable_plugin(
            plugin_id,
            enabled=body.enabled,
            operator=body.operator,
            granted_permissions=body.granted_permissions,
        )

    @app.post("/v1/orchestrations", status_code=status.HTTP_202_ACCEPTED)
    async def create_orchestration(
        body: CreateOrchestrationRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.orchestration_service.create_orchestration(
            OrchestrationInput(
                session_id=body.session_id,
                input_text=body.input_text,
                tasks=[
                    OrchestrationTaskInput(
                        profile=item.profile,
                        title=item.title,
                        input_text=item.input_text,
                        depends_on=item.depends_on,
                        metadata=dict(item.metadata),
                    )
                    for item in body.tasks
                ],
                max_parallel_agents=body.max_parallel_agents,
                continue_on_failure=body.continue_on_failure,
                metadata=dict(body.metadata),
            )
        )

    @app.get("/v1/orchestrations")
    async def list_orchestrations(
        session_id: str | None = Query(default=None),
        container: AppContainer = Depends(get_container),
    ):
        return await container.orchestration_service.list_orchestrations(session_id=session_id)

    @app.get("/v1/orchestrations/{orchestration_id}")
    async def get_orchestration(
        orchestration_id: str,
        container: AppContainer = Depends(get_container),
    ):
        orchestration = await container.orchestration_service.get_orchestration(orchestration_id)
        if orchestration is None:
            raise HTTPException(status_code=404, detail="Orchestration not found.")
        return orchestration

    @app.get("/v1/orchestrations/{orchestration_id}/events")
    async def get_orchestration_events(
        orchestration_id: str,
        container: AppContainer = Depends(get_container),
    ):
        return await container.orchestration_service.list_events(orchestration_id)

    @app.post("/v1/orchestrations/{orchestration_id}/pause")
    async def pause_orchestration(
        orchestration_id: str,
        _body: OrchestrationActionRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.orchestration_service.pause_orchestration(orchestration_id)

    @app.post("/v1/orchestrations/{orchestration_id}/resume")
    async def resume_orchestration(
        orchestration_id: str,
        _body: OrchestrationActionRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.orchestration_service.resume_orchestration(orchestration_id)

    @app.post("/v1/orchestrations/{orchestration_id}/cancel")
    async def cancel_orchestration(
        orchestration_id: str,
        _body: OrchestrationActionRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.orchestration_service.cancel_orchestration(orchestration_id)

    @app.post("/v1/runs", status_code=status.HTTP_202_ACCEPTED)
    async def create_run(
        body: CreateRunRequest,
        container: AppContainer = Depends(get_container),
    ):
        try:
            return await container.run_service.create_run(
                RunInput(
                    session_id=body.session_id,
                    input_text=body.input_text,
                    mode=body.mode,
                    composer_intents=body.composer_intents,
                    attachment_ids=body.attachment_ids,
                    confirm_plan=body.confirm_plan,
                    max_thinking_length=body.max_thinking_length,
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/v1/runs/{run_id}")
    async def get_run(run_id: str, container: AppContainer = Depends(get_container)):
        run = await container.run_service.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        return run

    @app.get("/v1/runs/{run_id}/metrics")
    async def get_run_metrics(run_id: str, container: AppContainer = Depends(get_container)):
        metrics = await container.run_service.get_run_metrics(run_id)
        if metrics is None:
            raise HTTPException(status_code=404, detail="Run metrics not found.")
        return metrics

    @app.get("/v1/cost/reports")
    async def get_cost_report(
        session_id: str | None = Query(default=None),
        container: AppContainer = Depends(get_container),
    ):
        return await container.run_service.get_cost_report(session_id=session_id)

    @app.get("/v1/runs/{run_id}/plan")
    async def get_plan(run_id: str, container: AppContainer = Depends(get_container)):
        plan = await container.run_service.get_plan(run_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Plan not found.")
        return plan

    @app.put("/v1/runs/{run_id}/plan")
    async def update_plan(
        run_id: str,
        body: UpdatePlanRequest,
        container: AppContainer = Depends(get_container),
    ):
        plan = await container.run_service.update_plan(
            run_id,
            body.model_dump(exclude_none=True),
        )
        await container.runtime_store.append_event(
            EventRecord(
                run_id=run_id,
                session_id=plan.session_id,
                event_type=EventType.PLAN_UPDATED,
                payload=plan.model_dump(mode="json"),
            )
        )
        return plan

    @app.post("/v1/runs/{run_id}/execute_plan", status_code=status.HTTP_202_ACCEPTED)
    async def execute_plan(
        run_id: str,
        body: ExecutePlanRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.run_service.execute_plan(run_id, operator=body.operator)

    @app.get("/v1/runs/{run_id}/events")
    async def get_events(
        run_id: str,
        request: Request,
        stream: bool = Query(default=False),
        container: AppContainer = Depends(get_container),
    ):
        events = await container.run_service.list_events(run_id)
        if not stream:
            return events
        return StreamingResponse(
            _event_stream(
                run_id=run_id,
                initial_events=events,
                request=request,
                container=container,
            ),
            media_type="text/event-stream",
        )

    @app.post("/v1/runs/{run_id}/approve")
    async def approve_run(
        run_id: str,
        body: ApproveRunRequest,
        container: AppContainer = Depends(get_container),
    ):
        try:
            return await container.run_service.approve_run(
                run_id,
                approved=body.approved,
                operator=body.operator,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/v1/memory/search")
    async def search_memory(
        body: MemorySearchRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.run_service.search_memory(body.query)

    @app.post("/v1/search")
    async def search_content(
        body: SearchRequest,
        _actor=Depends(require_permission("search.read")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.search_service.search(
            body.query,
            limit=body.limit,
            include_history=body.include_history,
        )

    @app.get("/v1/search/history")
    async def search_history(
        query: str = Query(...),
        limit: int | None = Query(default=None, ge=1),
        _actor=Depends(require_permission("search.read")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.memory_service.search_history(
            query,
            limit=limit or container.settings.history_result_limit,
        )

    @app.post("/v1/search/index")
    async def index_search_corpus(
        body: SearchIndexRequest,
        _actor=Depends(require_permission("search.write")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.search_service.index_workspace(limit_files=body.limit_files)

    @app.get("/v1/config/project")
    async def get_project_config(container: AppContainer = Depends(get_container)):
        return {
            "config": container.config_service.load_project_config(),
            "version": container.config_service.version(),
            "active_settings": container.settings.model_dump(mode="json"),
        }

    @app.put("/v1/config/project")
    async def put_project_config(
        body: ProjectConfigRequest,
        container: AppContainer = Depends(get_container),
    ):
        config = container.config_service.save_project_config(body.payload)
        return {
            "config": config,
            "version": container.config_service.version(),
        }

    @app.post("/v1/config/project/reload")
    async def reload_project_config(container: AppContainer = Depends(get_container)):
        settings = container.reload_configuration()
        return {
            "status": "ok",
            "version": container.config_service.version(),
            "active_settings": settings.model_dump(mode="json"),
        }

    @app.post("/v1/config/reload")
    async def reload_config(container: AppContainer = Depends(get_container)):
        settings = container.reload_configuration()
        return {
            "status": "ok",
            "version": container.config_service.version(),
            "active_settings": settings.model_dump(mode="json"),
        }

    @app.get("/v1/env")
    async def list_env(
        reveal: bool = Query(default=False),
        container: AppContainer = Depends(get_container),
    ):
        return container.env_service.list_entries(reveal=reveal)

    @app.get("/v1/env/{key}")
    async def get_env(
        key: str,
        reveal: bool = Query(default=False),
        container: AppContainer = Depends(get_container),
    ):
        return container.env_service.get_entry(key, reveal=reveal)

    @app.post("/v1/env", status_code=status.HTTP_201_CREATED)
    async def create_env(
        body: EnvSetRequest,
        container: AppContainer = Depends(get_container),
    ):
        return container.env_service.set_entry(
            body.key,
            body.value,
            sensitive=body.sensitive,
        )

    @app.put("/v1/env/{key}")
    async def update_env(
        key: str,
        body: EnvUpdateRequest,
        container: AppContainer = Depends(get_container),
    ):
        return container.env_service.set_entry(
            key,
            body.value,
            sensitive=body.sensitive,
        )

    @app.delete("/v1/env/{key}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_env(
        key: str,
        container: AppContainer = Depends(get_container),
    ):
        container.env_service.delete_entry(key)
        return None

    @app.get("/v1/audits")
    async def list_audits(
        run_id: str | None = Query(default=None),
        container: AppContainer = Depends(get_container),
    ):
        return await container.run_service.list_audits(run_id=run_id)

    @app.get("/v1/audits/{audit_id}")
    async def get_audit(audit_id: str, container: AppContainer = Depends(get_container)):
        audit = await container.run_service.get_audit(audit_id)
        if audit is None:
            raise HTTPException(status_code=404, detail="Audit not found.")
        return audit

    @app.post("/v1/audits/export")
    async def export_audits(
        body: ExportAuditsRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.run_service.export_audits(
            run_id=body.run_id,
            export_format=body.format,
        )

    @app.post("/v1/edits/preview")
    async def preview_edit(
        body: EditPreviewRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.edit_service.preview_edit(
            EditPreviewInput(
                session_id=body.session_id,
                run_id=body.run_id,
                path=body.path,
                reason=body.reason,
                old_text=body.old_text,
                new_text=body.new_text,
                content=body.content,
                replace_all=body.replace_all,
                append=body.append,
            )
        )

    @app.post("/v1/edits/commit")
    async def commit_edit(
        body: EditCommitRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.edit_service.commit_edit(body.edit_id)

    @app.post("/v1/edits/{edit_id}/rollback")
    async def rollback_edit(
        edit_id: str,
        container: AppContainer = Depends(get_container),
    ):
        return await container.edit_service.rollback_edit(edit_id)

    @app.get("/v1/git/status")
    async def git_status(container: AppContainer = Depends(get_container)):
        return await container.git_service.status()

    @app.get("/v1/git/branches")
    async def git_branches(container: AppContainer = Depends(get_container)):
        return await container.git_service.branches()

    @app.get("/v1/git/diff")
    async def git_diff(
        staged: bool = Query(default=False),
        path: str | None = Query(default=None),
        container: AppContainer = Depends(get_container),
    ):
        return await container.git_service.diff(staged=staged, path=path)

    @app.get("/v1/git/blame")
    async def git_blame(
        path: str = Query(...),
        start_line: int = Query(default=1, ge=1),
        end_line: int | None = Query(default=None, ge=1),
        container: AppContainer = Depends(get_container),
    ):
        return await container.git_service.blame(
            path=path,
            start_line=start_line,
            end_line=end_line,
        )

    @app.post("/v1/git/branches")
    async def create_git_branch(
        body: CreateGitBranchRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.git_service.create_branch(
            name=body.name,
            checkout=body.checkout,
        )

    @app.post("/v1/git/checkout")
    async def git_checkout(
        body: GitCheckoutRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.git_service.checkout(ref=body.ref)

    @app.post("/v1/git/commit")
    async def git_commit(
        body: GitCommitRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.git_service.commit(
            message=body.message,
            add_all=body.add_all,
            paths=body.paths,
        )

    @app.post("/v1/files", status_code=status.HTTP_201_CREATED)
    async def upload_files(
        session_id: str | None = Form(default=None),
        files: list[UploadFile] = File(...),
        container: AppContainer = Depends(get_container),
    ):
        stored: list[UploadedFileRecord] = []
        for upload in files:
            content = await upload.read()
            suffix = ""
            if "." in upload.filename:
                suffix = "." + upload.filename.rsplit(".", 1)[-1]
            handle = await container.object_store.put_bytes(
                "uploads",
                content,
                suffix=suffix or ".bin",
            )
            file_record = UploadedFileRecord(
                session_id=session_id,
                name=upload.filename,
                content_type=upload.content_type or "application/octet-stream",
                size=len(content),
                storage_handle=handle,
            )
            await container.runtime_store.save_file(file_record)
            stored.append(file_record)
        return stored

    @app.get("/v1/files")
    async def list_files(
        session_id: str | None = Query(default=None),
        container: AppContainer = Depends(get_container),
    ):
        return await container.runtime_store.list_files(session_id=session_id)

    @app.get("/v1/files/{file_id}/content")
    async def get_file_content(
        file_id: str,
        container: AppContainer = Depends(get_container),
    ):
        file_record = await container.runtime_store.get_file(file_id)
        if file_record is None:
            raise HTTPException(status_code=404, detail="File not found.")
        return FileResponse(
            container.object_store.path_for(file_record.storage_handle),
            media_type=file_record.content_type,
            filename=file_record.name,
        )

    @app.post("/v1/files/{file_id}/analyze")
    async def analyze_file(
        file_id: str,
        _actor=Depends(require_permission("images.read")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.image_service.analyze_file(file_id=file_id, mode="analyze")

    @app.post("/v1/files/{file_id}/ocr")
    async def ocr_file(
        file_id: str,
        _actor=Depends(require_permission("images.write")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.image_service.analyze_file(file_id=file_id, mode="ocr")

    @app.get("/v1/files/{file_id}/analyses")
    async def list_file_analyses(
        file_id: str,
        _actor=Depends(require_permission("images.read")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.image_service.list_analyses(file_id)

    @app.post("/v1/auth/bootstrap", status_code=status.HTTP_201_CREATED)
    async def bootstrap_local_user(
        body: BootstrapUserRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.auth_service.bootstrap_local_user(body.username, role=body.role)

    @app.get("/v1/auth/me")
    async def auth_me(actor=Depends(get_actor)):
        return {
            "user": actor.user,
            "token": actor.token,
            "permissions": sorted(actor.permissions),
        }

    @app.get("/v1/auth/users")
    async def list_users(
        _actor=Depends(require_permission("auth.read")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.auth_service.list_users()

    @app.post("/v1/auth/tokens", status_code=status.HTTP_201_CREATED)
    async def issue_token(
        body: CreateApiTokenRequest,
        _actor=Depends(require_permission("auth.write")),
        container: AppContainer = Depends(get_container),
    ):
        token, plain = await container.auth_service.issue_token(body.user_id, name=body.name)
        return {
            "token": token,
            "plain_text_token": plain,
        }

    @app.get("/v1/auth/users/{user_id}/tokens")
    async def list_tokens(
        user_id: str,
        _actor=Depends(require_permission("auth.read")),
        container: AppContainer = Depends(get_container),
    ):
        return await container.auth_service.list_tokens(user_id)

    @app.get("/v1/auth/preferences")
    async def get_preferences(
        workspace_scope: str | None = Query(default=None),
        actor=Depends(get_actor),
        container: AppContainer = Depends(get_container),
    ):
        return await container.auth_service.get_preferences(
            actor.user.user_id,
            workspace_scope=workspace_scope,
        )

    @app.put("/v1/auth/preferences")
    async def update_preferences(
        body: UpdatePreferencesRequest,
        actor=Depends(get_actor),
        container: AppContainer = Depends(get_container),
    ):
        return await container.auth_service.update_preferences(
            actor.user.user_id,
            body.payload,
            workspace_scope=body.workspace_scope,
        )

    @app.get("/v1/auth/sso/status")
    async def get_sso_status(container: AppContainer = Depends(get_container)):
        return container.sso_service.status()

    @app.post("/v1/auth/sso/start")
    async def start_sso(container: AppContainer = Depends(get_container)):
        return container.sso_service.start()

    @app.get("/v1/auth/sso/sessions/{state}")
    async def get_sso_session(state: str, container: AppContainer = Depends(get_container)):
        return await container.sso_service.get_session(state)

    @app.get("/v1/auth/sso/callback")
    async def sso_callback(
        request: Request,
        code: str | None = Query(default=None),
        state: str | None = Query(default=None),
        format: Literal["html", "json"] = Query(default="html"),
        container: AppContainer = Depends(get_container),
    ):
        wants_html = format == "html" and "application/json" not in request.headers.get("accept", "")
        try:
            payload = await container.sso_service.callback(code=code, state=state)
        except SsoServiceError as exc:
            if wants_html:
                return HTMLResponse(
                    _render_sso_callback_page(
                        title="Sign-in failed",
                        message=str(exc),
                        status="failed",
                    ),
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            raise
        if wants_html:
            return HTMLResponse(
                _render_sso_callback_page(
                    title="Sign-in complete",
                    message=str(payload.get("message", "Return to the Dodo desktop app to continue.")),
                    status="completed",
                )
            )
        return payload

    @app.post("/v1/test/runs", status_code=status.HTTP_201_CREATED)
    async def create_test_run(
        body: CreateTestRunRequest,
        container: AppContainer = Depends(get_container),
    ):
        return await container.testing_service.run_test(
            session_id=body.session_id,
            run_id=body.run_id,
            target=body.target,
            coverage=body.coverage,
        )

    @app.get("/v1/test/runs")
    async def list_test_runs(
        session_id: str | None = Query(default=None),
        run_id: str | None = Query(default=None),
        container: AppContainer = Depends(get_container),
    ):
        return await container.testing_service.list_test_runs(
            session_id=session_id,
            run_id=run_id,
        )

    @app.get("/v1/test/runs/{test_run_id}")
    async def get_test_run(
        test_run_id: str,
        container: AppContainer = Depends(get_container),
    ):
        record = await container.testing_service.get_test_run(test_run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Test run not found.")
        return record

    @app.get("/v1/test/runs/{test_run_id}/output")
    async def get_test_run_output(
        test_run_id: str,
        container: AppContainer = Depends(get_container),
    ):
        return {"output": await container.testing_service.get_output(test_run_id)}

    @app.get("/v1/test/runs/{test_run_id}/coverage")
    async def get_test_run_coverage(
        test_run_id: str,
        container: AppContainer = Depends(get_container),
    ):
        return await container.testing_service.get_coverage(test_run_id)

    @app.exception_handler(GitNotRepositoryError)
    async def handle_git_repo_error(_request: Request, exc: GitNotRepositoryError):
        return _json_error(status.HTTP_409_CONFLICT, str(exc))

    @app.exception_handler(GitOperationError)
    async def handle_git_operation_error(_request: Request, exc: GitOperationError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(EditNotFoundError)
    async def handle_edit_not_found(_request: Request, exc: EditNotFoundError):
        return _json_error(status.HTTP_404_NOT_FOUND, str(exc))

    @app.exception_handler(EditConflictError)
    async def handle_edit_conflict(_request: Request, exc: EditConflictError):
        return _json_error(status.HTTP_409_CONFLICT, str(exc))

    @app.exception_handler(EditOperationError)
    async def handle_edit_operation_error(_request: Request, exc: EditOperationError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(PlanNotFoundError)
    async def handle_plan_not_found(_request: Request, exc: PlanNotFoundError):
        return _json_error(status.HTTP_404_NOT_FOUND, str(exc))

    @app.exception_handler(PlanServiceError)
    async def handle_plan_error(_request: Request, exc: PlanServiceError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(OrchestrationNotFoundError)
    async def handle_orchestration_not_found(_request: Request, exc: OrchestrationNotFoundError):
        return _json_error(status.HTTP_404_NOT_FOUND, str(exc))

    @app.exception_handler(OrchestrationServiceError)
    async def handle_orchestration_error(_request: Request, exc: OrchestrationServiceError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(ConfigServiceError)
    async def handle_config_error(_request: Request, exc: ConfigServiceError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(EnvServiceError)
    async def handle_env_error(_request: Request, exc: EnvServiceError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(TestFrameworkNotDetectedError)
    async def handle_test_framework_error(_request: Request, exc: TestFrameworkNotDetectedError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(TestRunNotFoundError)
    async def handle_test_run_not_found(_request: Request, exc: TestRunNotFoundError):
        return _json_error(status.HTTP_404_NOT_FOUND, str(exc))

    @app.exception_handler(TestServiceError)
    async def handle_test_service_error(_request: Request, exc: TestServiceError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(McpServerNotFoundError)
    async def handle_mcp_server_not_found(_request: Request, exc: McpServerNotFoundError):
        return _json_error(status.HTTP_404_NOT_FOUND, str(exc))

    @app.exception_handler(McpServiceError)
    async def handle_mcp_service_error(_request: Request, exc: McpServiceError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(PluginNotFoundError)
    async def handle_plugin_not_found(_request: Request, exc: PluginNotFoundError):
        return _json_error(status.HTTP_404_NOT_FOUND, str(exc))

    @app.exception_handler(PluginManagerError)
    async def handle_plugin_error(_request: Request, exc: PluginManagerError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(AuthPermissionError)
    async def handle_auth_permission_error(_request: Request, exc: AuthPermissionError):
        return _json_error(status.HTTP_403_FORBIDDEN, str(exc))

    @app.exception_handler(AuthServiceError)
    async def handle_auth_error(_request: Request, exc: AuthServiceError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(SsoServiceError)
    async def handle_sso_error(_request: Request, exc: SsoServiceError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    @app.exception_handler(ImageServiceError)
    async def handle_image_error(_request: Request, exc: ImageServiceError):
        return _json_error(status.HTTP_400_BAD_REQUEST, str(exc))

    return app


async def _event_stream(
    *,
    run_id: str,
    initial_events,
    request: Request | None,
    container: AppContainer,
) -> AsyncIterator[str]:
    terminal_types = {EventType.RUN_COMPLETED, EventType.RUN_FAILED}
    sent_ids: set[str] = set()
    queue = await container.run_service.subscribe_events(run_id)
    try:
        for event in initial_events:
            sent_ids.add(event.event_id)
            yield f"data: {json.dumps(event.model_dump(mode='json'), ensure_ascii=False)}\n\n"
            if event.event_type in terminal_types:
                return
        while True:
            if request is not None and await request.is_disconnected():
                break
            try:
                event = await asyncio.wait_for(queue.get(), timeout=10.0)
            except TimeoutError:
                run = await container.run_service.get_run(run_id)
                if run is not None and run.status in {
                    RunStatus.COMPLETED,
                    RunStatus.FAILED,
                    RunStatus.ABORTED,
                }:
                    break
                yield ": keepalive\n\n"
                continue
            if event.event_id in sent_ids:
                continue
            sent_ids.add(event.event_id)
            yield f"data: {json.dumps(event.model_dump(mode='json'), ensure_ascii=False)}\n\n"
            if event.event_type in terminal_types:
                break
    finally:
        await container.run_service.unsubscribe_events(run_id, queue)


def _render_sso_callback_page(*, title: str, message: str, status: str) -> str:
    accent = "#10a37f" if status == "completed" else "#ff7b7b"
    label = "Success" if status == "completed" else "Error"
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{title}</title>
    <style>
      :root {{
        color-scheme: dark;
        --bg: #0b0f14;
        --panel: #121923;
        --border: #253142;
        --text: #e6edf3;
        --muted: #95a2b3;
        --accent: {accent};
      }}
      * {{ box-sizing: border-box; }}
      body {{
        margin: 0;
        min-height: 100vh;
        display: grid;
        place-items: center;
        background: radial-gradient(circle at top, #162232 0%, var(--bg) 55%);
        color: var(--text);
        font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      }}
      .card {{
        width: min(92vw, 520px);
        border: 1px solid var(--border);
        background: color-mix(in srgb, var(--panel) 92%, black);
        border-radius: 24px;
        padding: 28px;
        box-shadow: 0 20px 60px rgba(0, 0, 0, 0.35);
      }}
      .badge {{
        display: inline-flex;
        align-items: center;
        gap: 8px;
        border-radius: 999px;
        padding: 6px 10px;
        background: rgba(255, 255, 255, 0.04);
        color: var(--muted);
        font-size: 12px;
      }}
      .dot {{
        width: 8px;
        height: 8px;
        border-radius: 999px;
        background: var(--accent);
      }}
      h1 {{ margin: 16px 0 10px; font-size: 26px; }}
      p {{ margin: 0; color: var(--muted); }}
      .hint {{ margin-top: 20px; font-size: 12px; }}
    </style>
  </head>
  <body>
    <main class="card">
      <div class="badge"><span class="dot"></span>{label}</div>
      <h1>{title}</h1>
      <p>{message}</p>
      <p class="hint">You can close this page and return to the Dodo desktop app.</p>
    </main>
  </body>
</html>"""


def _json_error(status_code: int, detail: str):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=status_code, content={"detail": detail})
