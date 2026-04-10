from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient

from dodo.api import create_app
from dodo.core.container import AppContainer
from dodo.core.model_gateway import SequenceModelGateway
from dodo.core.types import ModelTurn, OrchestrationInput, RunInput, RunMode, TokenUsage, ToolCall
from dodo.settings import Settings


TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+yF9kAAAAASUVORK5CYII="
)


def _git(cwd: Path, *args: str) -> str:
    process = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return process.stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")


def _wait_for_run_status(client: TestClient, run_id: str, expected: str) -> dict:
    for _ in range(50):
        response = client.get(f"/v1/runs/{run_id}")
        if response.status_code == 200 and response.json()["status"] == expected:
            return response.json()
        time.sleep(0.02)
    raise AssertionError(f"run {run_id} did not reach status {expected}")


def _wait_for_orchestration_status(client: TestClient, orchestration_id: str, expected: str) -> dict:
    for _ in range(80):
        response = client.get(f"/v1/orchestrations/{orchestration_id}")
        if response.status_code == 200 and response.json()["orchestration"]["status"] == expected:
            return response.json()
        time.sleep(0.03)
    raise AssertionError(
        f"orchestration {orchestration_id} did not reach status {expected}"
    )


async def _create_run_and_wait(
    container: AppContainer,
    input_data: RunInput,
    *,
    expected_status: str,
):
    result = await container.run_service.create_run(input_data)
    for _ in range(50):
        run = await container.run_service.get_run(result.run.run_id)
        if run is not None and run.status.value == expected_status:
            return result
        await asyncio.sleep(0.02)
    raise AssertionError(f"run {result.run.run_id} did not reach status {expected_status}")


async def _create_orchestration_and_wait(
    container: AppContainer,
    *,
    session_id: str,
    input_text: str,
    expected_status: str,
):
    result = await container.orchestration_service.create_orchestration(
        OrchestrationInput(session_id=session_id, input_text=input_text)
    )
    for _ in range(120):
        payload = await container.orchestration_service.get_orchestration(
            result.orchestration.orchestration_id
        )
        if payload is not None and payload.orchestration.status.value == expected_status:
            return payload
        await asyncio.sleep(0.03)
    raise AssertionError(
        f"orchestration {result.orchestration.orchestration_id} did not reach status {expected_status}"
    )


def test_api_lists_sessions_and_runs(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    container = AppContainer(
        settings,
        model_gateway=SequenceModelGateway(
            [ModelTurn(action_type="final_answer", message="done")]
        ),
    )
    client = TestClient(create_app(container))

    session = client.post("/v1/sessions", json={"metadata": {"title": "Test session"}}).json()
    create_response = client.post(
        "/v1/runs",
        json={
          "session_id": session["session_id"],
          "input_text": "hello",
          "mode": "auto",
          "composer_intents": {"search": False, "think": False, "canvas": False},
          "attachment_ids": [],
        },
    )

    assert create_response.status_code == 202
    sessions = client.get("/v1/sessions").json()
    runs = client.get(f"/v1/sessions/{session['session_id']}/runs").json()

    assert any(item["session_id"] == session["session_id"] for item in sessions)
    assert len(runs) == 1
    assert runs[0]["input_text"] == "hello"


def test_api_deletes_session_and_related_runs(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="memory",
    )
    container = AppContainer(
        settings,
        model_gateway=SequenceModelGateway(
            [ModelTurn(action_type="final_answer", message="done")]
        ),
    )
    client = TestClient(create_app(container))

    session = client.post("/v1/sessions", json={"metadata": {"title": "Delete me"}}).json()
    run_response = client.post(
        "/v1/runs",
        json={
            "session_id": session["session_id"],
            "input_text": "hello",
            "mode": "auto",
            "composer_intents": {"search": False, "think": False, "canvas": False},
            "attachment_ids": [],
        },
    )
    assert run_response.status_code == 202
    run_id = run_response.json()["run"]["run_id"]
    _wait_for_run_status(client, run_id, "completed")

    delete_response = client.delete(f"/v1/sessions/{session['session_id']}")
    assert delete_response.status_code == 204

    sessions = client.get("/v1/sessions").json()
    runs = client.get(f"/v1/sessions/{session['session_id']}/runs").json()
    assert not any(item["session_id"] == session["session_id"] for item in sessions)
    assert runs == []


def test_api_system_status_endpoint(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    client = TestClient(create_app(AppContainer(settings)))

    response = client.get("/v1/system/status")
    assert response.status_code == 200
    payload = response.json()
    assert "sandbox" in payload
    assert "runtime_store_backend" in payload
    assert "observability_enabled" in payload


def test_api_auth_preferences_endpoints(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="memory",
    )
    client = TestClient(create_app(AppContainer(settings)))

    initial_response = client.get("/v1/auth/preferences")
    assert initial_response.status_code == 200
    assert initial_response.json() == {}

    update_response = client.put(
        "/v1/auth/preferences",
        json={"payload": {"theme": "light", "shortcuts_enabled": False}},
    )
    assert update_response.status_code == 200
    assert update_response.json()["theme"] == "light"
    assert update_response.json()["shortcuts_enabled"] is False

    after_response = client.get("/v1/auth/preferences")
    assert after_response.status_code == 200
    assert after_response.json()["theme"] == "light"
    assert after_response.json()["shortcuts_enabled"] is False


def test_api_auth_preferences_support_workspace_scope(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="memory",
    )
    client = TestClient(create_app(AppContainer(settings)))

    global_response = client.put(
        "/v1/auth/preferences",
        json={"payload": {"theme": "dark"}},
    )
    assert global_response.status_code == 200
    assert global_response.json()["theme"] == "dark"

    scoped_response = client.put(
        "/v1/auth/preferences",
        json={
            "payload": {"shortcuts_enabled": False},
            "workspace_scope": "/workspace/project-a",
        },
    )
    assert scoped_response.status_code == 200
    assert scoped_response.json()["theme"] == "dark"
    assert scoped_response.json()["shortcuts_enabled"] is False

    get_scoped = client.get("/v1/auth/preferences", params={"workspace_scope": "/workspace/project-a"})
    assert get_scoped.status_code == 200
    assert get_scoped.json()["theme"] == "dark"
    assert get_scoped.json()["shortcuts_enabled"] is False

    get_other = client.get("/v1/auth/preferences", params={"workspace_scope": "/workspace/project-b"})
    assert get_other.status_code == 200
    assert get_other.json()["theme"] == "dark"
    assert "shortcuts_enabled" not in get_other.json()


def test_api_auth_sso_endpoints(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        sso_enabled=True,
        sso_provider="oidc",
        sso_client_id="desktop-client",
        sso_token_url="https://sso.example.com/oauth2/token",
        sso_userinfo_url="https://sso.example.com/oauth2/userinfo",
        sso_auth_url="https://sso.example.com/oauth2/authorize",
        sso_callback_url="http://127.0.0.1:8000/v1/auth/sso/callback",
        sso_scope="openid profile email",
    )
    client = TestClient(create_app(AppContainer(settings)))

    status_response = client.get("/v1/auth/sso/status")
    assert status_response.status_code == 200
    assert status_response.json()["enabled"] is True
    assert status_response.json()["configured"] is True

    start_response = client.post("/v1/auth/sso/start")
    assert start_response.status_code == 200
    payload = start_response.json()
    assert payload["enabled"] is True
    assert payload["configured"] is True
    assert payload["mode"] == "ready"
    assert payload["auth_url"].startswith("https://sso.example.com/oauth2/authorize?")
    assert "code_challenge_method=S256" in payload["auth_url"]
    assert "code_challenge=" in payload["auth_url"]


def test_api_auth_sso_callback_issues_local_token(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        sso_enabled=True,
        sso_provider="oidc",
        sso_client_id="desktop-client",
        sso_token_url="https://sso.example.com/oauth2/token",
        sso_userinfo_url="https://sso.example.com/oauth2/userinfo",
        sso_auth_url="https://sso.example.com/oauth2/authorize",
        sso_callback_url="http://127.0.0.1:8000/v1/auth/sso/callback",
        sso_scope="openid profile email",
    )
    container = AppContainer(settings)

    async def fake_exchange_code(code: str, *, state: str) -> dict[str, object]:
        assert code == "test-code"
        session = await container.sso_service.get_session(state)
        assert session["status"] == "pending"
        return {"access_token": "access-123"}

    async def fake_fetch_userinfo(access_token: str) -> dict[str, object]:
        assert access_token == "access-123"
        return {"preferred_username": "sso-user", "email": "sso@example.com"}

    container.sso_service._exchange_code = fake_exchange_code  # type: ignore[method-assign]
    container.sso_service._fetch_userinfo = fake_fetch_userinfo  # type: ignore[method-assign]
    client = TestClient(create_app(container))

    start_response = client.post("/v1/auth/sso/start")
    assert start_response.status_code == 200
    state = start_response.json()["state"]

    callback_response = client.get(
        "/v1/auth/sso/callback",
        params={"code": "test-code", "state": state, "format": "json"},
    )
    assert callback_response.status_code == 200
    assert callback_response.json()["mode"] == "completed"

    session_response = client.get(f"/v1/auth/sso/sessions/{state}")
    assert session_response.status_code == 200
    session_payload = session_response.json()
    assert session_payload["status"] == "completed"
    assert session_payload["username"] == "sso-user"
    assert session_payload["plain_text_token"].startswith("dodo_")

    me_response = client.get(
        "/v1/auth/me",
        headers={"x-dodo-token": session_payload["plain_text_token"]},
    )
    assert me_response.status_code == 200
    assert me_response.json()["user"]["username"] == "sso-user"


def test_api_auth_sso_callback_returns_html_by_default(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        sso_enabled=True,
        sso_provider="oidc",
        sso_client_id="desktop-client",
        sso_token_url="https://sso.example.com/oauth2/token",
        sso_userinfo_url="https://sso.example.com/oauth2/userinfo",
        sso_auth_url="https://sso.example.com/oauth2/authorize",
        sso_callback_url="http://127.0.0.1:8000/v1/auth/sso/callback",
        sso_scope="openid profile email",
    )
    container = AppContainer(settings)

    async def fake_exchange_code(code: str, *, state: str) -> dict[str, object]:
        return {"access_token": "access-123"}

    async def fake_fetch_userinfo(access_token: str) -> dict[str, object]:
        return {"preferred_username": "html-user"}

    container.sso_service._exchange_code = fake_exchange_code  # type: ignore[method-assign]
    container.sso_service._fetch_userinfo = fake_fetch_userinfo  # type: ignore[method-assign]
    client = TestClient(create_app(container))

    start_response = client.post("/v1/auth/sso/start")
    state = start_response.json()["state"]

    callback_response = client.get(
        "/v1/auth/sso/callback",
        params={"code": "test-code", "state": state},
        headers={"accept": "text/html"},
    )
    assert callback_response.status_code == 200
    assert "text/html" in callback_response.headers["content-type"]
    assert "Sign-in complete" in callback_response.text


def test_api_mcp_server_lifecycle(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'mcp-api.sqlite3'}",
        mcp_local_allowlist_json='["local-fs"]',
    )
    client = TestClient(create_app(AppContainer(settings)))

    create_response = client.post(
        "/v1/mcp/servers",
        json={
            "name": "local-fs",
            "transport": "local",
            "command": "uvx",
            "args": ["mcp-server-filesystem"],
            "declared_tools": [
                {"name": "read_file", "description": "Read local files", "input_schema": {"type": "object"}}
            ],
        },
    )
    assert create_response.status_code == 201
    payload = create_response.json()
    server_id = payload["server"]["server_id"]
    assert payload["server"]["trusted"] is True
    assert payload["server"]["status"] == "active"

    list_response = client.get("/v1/mcp/servers")
    assert list_response.status_code == 200
    assert any(item["server"]["server_id"] == server_id for item in list_response.json())

    reload_response = client.post(f"/v1/mcp/servers/{server_id}/reload")
    assert reload_response.status_code == 200
    assert reload_response.json()["server"]["metadata"]["reload_count"] >= 1

    delete_response = client.delete(f"/v1/mcp/servers/{server_id}")
    assert delete_response.status_code == 204


def test_api_plugin_lifecycle(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    plugin_dir = workspace / ".dodo" / "plugins" / "local-helper"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps(
            {
                "name": "local-helper",
                "version": "0.2.0",
                "permissions": ["workspace.read"],
            }
        ),
        encoding="utf-8",
    )

    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'plugin-api.sqlite3'}",
        plugin_local_allowlist_json='["local-helper"]',
    )
    client = TestClient(create_app(AppContainer(settings)))

    list_response = client.get("/v1/plugins")
    assert list_response.status_code == 200
    assert len(list_response.json()) == 1
    plugin_id = list_response.json()[0]["plugin"]["plugin_id"]
    assert list_response.json()[0]["plugin"]["enabled"] is True

    get_response = client.get(f"/v1/plugins/{plugin_id}")
    assert get_response.status_code == 200
    assert get_response.json()["plugin"]["name"] == "local-helper"

    remote_create = client.post(
        "/v1/plugins",
        json={
            "source": "remote",
            "name": "remote-helper",
            "remote_url": "https://example.com/plugins/remote-helper.json",
            "permissions": ["network.read"],
        },
    )
    assert remote_create.status_code == 201
    remote_plugin_id = remote_create.json()["plugin"]["plugin_id"]
    assert remote_create.json()["plugin"]["enabled"] is False

    enable_response = client.post(
        f"/v1/plugins/{remote_plugin_id}/enable",
        json={
            "enabled": True,
            "operator": "tester",
            "granted_permissions": ["network.read"],
        },
    )
    assert enable_response.status_code == 200
    assert enable_response.json()["plugin"]["enabled"] is True
    assert enable_response.json()["plugin"]["trusted"] is True


def test_api_uploads_files(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    client = TestClient(create_app(AppContainer(settings)))
    response = client.post(
        "/v1/files",
        data={"session_id": "sess_test"},
        files={"files": ("notes.txt", b"hello", "text/plain")},
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload[0]["name"] == "notes.txt"
    assert payload[0]["size"] == 5

    listed = client.get("/v1/files?session_id=sess_test")
    assert listed.status_code == 200
    assert listed.json()[0]["file_id"] == payload[0]["file_id"]


def test_api_image_analysis_endpoints(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'image-api.sqlite3'}",
    )
    client = TestClient(create_app(AppContainer(settings)))
    upload = client.post(
        "/v1/files",
        data={"session_id": "sess_image"},
        files={"files": ("pixel.png", TINY_PNG, "image/png")},
    )
    assert upload.status_code == 201
    file_id = upload.json()[0]["file_id"]

    analyze = client.post(f"/v1/files/{file_id}/analyze")
    assert analyze.status_code == 200
    assert analyze.json()["file_id"] == file_id

    ocr = client.post(f"/v1/files/{file_id}/ocr")
    assert ocr.status_code == 200
    assert ocr.json()["mode"] == "ocr"

    analyses = client.get(f"/v1/files/{file_id}/analyses")
    assert analyses.status_code == 200
    assert len(analyses.json()) == 2


def test_api_search_auth_and_metrics_endpoints(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "README.md").write_text("Dodo search endpoint and auth coverage\n", encoding="utf-8")

    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'search-auth-api.sqlite3'}",
    )
    client = TestClient(create_app(AppContainer(settings)))

    search = client.post("/v1/search", json={"query": "auth coverage", "include_history": False})
    assert search.status_code == 200
    assert any(item["path"] == "README.md" for item in search.json())

    search_index = client.post("/v1/search/index", json={"limit_files": 5})
    assert search_index.status_code == 200
    assert search_index.json()["backend"] in {"disabled", "unavailable", "pgvector"}

    bootstrap = client.post("/v1/auth/bootstrap", json={"username": "viewer", "role": "viewer"})
    assert bootstrap.status_code == 201
    viewer_id = bootstrap.json()["user_id"]

    token_response = client.post("/v1/auth/tokens", json={"user_id": viewer_id, "name": "viewer-token"})
    assert token_response.status_code == 201
    viewer_token = token_response.json()["plain_text_token"]

    me = client.get("/v1/auth/me", headers={"x-dodo-token": viewer_token})
    assert me.status_code == 200
    assert me.json()["user"]["username"] == "viewer"

    denied = client.post(
        "/v1/plugins",
        json={"source": "remote", "name": "blocked", "remote_url": "https://example.com/plugin.json"},
        headers={"x-dodo-token": viewer_token},
    )
    assert denied.status_code == 403

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert "dodo_http_requests_total" in metrics.text


def test_api_git_endpoints(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("hello\nworld\n", encoding="utf-8")

    settings = Settings(
        workspace_root=repo,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        git_author_name="Dodo",
        git_author_email="dodo@example.com",
    )
    client = TestClient(create_app(AppContainer(settings)))

    status_response = client.get("/v1/git/status")
    diff_response = client.get("/v1/git/diff")
    branch_response = client.post("/v1/git/branches", json={"name": "feature/api", "checkout": True})
    commit_response = client.post(
        "/v1/git/commit",
        json={"message": "update readme", "add_all": True, "paths": []},
    )

    assert status_response.status_code == 200
    assert status_response.json()["branch"] == "main"
    assert "+world" in diff_response.json()["diff"]
    assert branch_response.status_code == 200
    assert branch_response.json()["current"] == "feature/api"
    assert commit_response.status_code == 200
    assert len(commit_response.json()["commit"]) == 40


def test_api_edit_preview_commit_and_rollback(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "draft.txt").write_text("before\n", encoding="utf-8")

    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'api-edits.sqlite3'}",
    )
    client = TestClient(create_app(AppContainer(settings)))

    preview_response = client.post(
        "/v1/edits/preview",
        json={
            "path": "draft.txt",
            "old_text": "before",
            "new_text": "after",
            "reason": "update draft",
        },
    )
    assert preview_response.status_code == 200
    payload = preview_response.json()
    assert payload["status"] == "previewed"
    assert "+after" in payload["diff_text"]
    assert (workspace / "draft.txt").read_text(encoding="utf-8") == "before\n"

    commit_response = client.post(
        "/v1/edits/commit",
        json={"edit_id": payload["edit_id"]},
    )
    assert commit_response.status_code == 200
    assert commit_response.json()["status"] == "committed"
    assert (workspace / "draft.txt").read_text(encoding="utf-8") == "after\n"

    rollback_response = client.post(f"/v1/edits/{payload['edit_id']}/rollback")
    assert rollback_response.status_code == 200
    assert rollback_response.json()["status"] == "rolled_back"
    assert (workspace / "draft.txt").read_text(encoding="utf-8") == "before\n"


def test_api_config_and_env_management(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
    )
    client = TestClient(create_app(AppContainer(settings)))

    config_response = client.put(
        "/v1/config/project",
        json={"payload": {"preferences": {"auto_commit": False}, "runtime": {"max_loops": 2}}},
    )
    assert config_response.status_code == 200
    assert config_response.json()["config"]["preferences"]["auto_commit"] is False

    reload_response = client.post("/v1/config/project/reload")
    assert reload_response.status_code == 200
    assert reload_response.json()["active_settings"]["git_auto_commit_enabled"] is False
    assert reload_response.json()["active_settings"]["max_loops"] == 2

    create_env_response = client.post(
        "/v1/env",
        json={"key": "DODO_MODEL_API_KEY", "value": "secret-value", "sensitive": True},
    )
    assert create_env_response.status_code == 201
    assert create_env_response.json()["is_encrypted"] is True

    get_env_response = client.get("/v1/env/DODO_MODEL_API_KEY")
    reveal_env_response = client.get("/v1/env/DODO_MODEL_API_KEY?reveal=true")
    assert get_env_response.status_code == 200
    assert get_env_response.json()["value"] != "secret-value"
    assert reveal_env_response.json()["value"] == "secret-value"

    delete_env_response = client.delete("/v1/env/DODO_MODEL_API_KEY")
    assert delete_env_response.status_code == 204


def test_api_plan_and_audit_endpoints(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'plans.sqlite3'}",
    )
    container = AppContainer(
        settings,
        model_gateway=SequenceModelGateway(
            [
                ModelTurn(
                    action_type="final_answer",
                    message="1. Inspect the workspace\n2. Implement the requested change\n3. Run validation",
                ),
                ModelTurn(
                    action_type="tool_use",
                    message="Need approval.",
                    tool_calls=[ToolCall(tool_name="run_command", arguments={"command": "echo hi"})],
                ),
            ]
        ),
    )
    client = TestClient(create_app(container))
    session = asyncio.run(container.run_service.create_session(metadata={"title": "plan-test"}))

    plan_run = asyncio.run(
        _create_run_and_wait(
            container,
            RunInput(
                session_id=session.session_id,
                input_text="Plan the implementation.",
                mode=RunMode.PLAN,
            ),
            expected_status="completed",
        )
    )

    get_plan_response = client.get(f"/v1/runs/{plan_run.run.run_id}/plan")
    assert get_plan_response.status_code == 200
    plan_payload = get_plan_response.json()
    assert len(plan_payload["steps"]) == 3
    assert plan_payload["status"] == "draft"

    update_plan_response = client.put(
        f"/v1/runs/{plan_run.run.run_id}/plan",
        json={"summary": "Updated plan summary", "confirmed": True},
    )
    assert update_plan_response.status_code == 200
    assert update_plan_response.json()["confirmed"] is True

    audit_run = asyncio.run(
        _create_run_and_wait(
            container,
            RunInput(
                session_id=session.session_id,
                input_text="Run a command requiring approval.",
                mode=RunMode.AUTO,
            ),
            expected_status="waiting_approval",
        )
    )
    waiting = client.get(f"/v1/runs/{audit_run.run.run_id}").json()
    assert waiting["status"] == "waiting_approval"

    list_audits_response = client.get(f"/v1/audits?run_id={audit_run.run.run_id}")
    assert list_audits_response.status_code == 200
    audits = list_audits_response.json()
    assert len(audits) >= 1
    audit_id = audits[0]["audit_id"]

    get_audit_response = client.get(f"/v1/audits/{audit_id}")
    assert get_audit_response.status_code == 200
    assert get_audit_response.json()["audit_id"] == audit_id

    export_response = client.post(
        "/v1/audits/export",
        json={"run_id": audit_run.run.run_id, "format": "jsonl"},
    )
    assert export_response.status_code == 200
    assert export_response.json()["count"] >= 1
    assert "handle" in export_response.json()


def test_api_orchestration_endpoints(tmp_path: Path) -> None:
    class ApiOrchestrationGateway:
        async def generate(self, *, prompt, conversation, tool_specs, state):  # noqa: ANN001
            user_message = conversation[-1].content if conversation else ""
            if "Profile: planner" in user_message:
                return ModelTurn(action_type="final_answer", message="Plan ready.")
            if "Profile: coder" in user_message:
                return ModelTurn(action_type="final_answer", message="Implementation finished.")
            if "Profile: reviewer" in user_message:
                return ModelTurn(action_type="final_answer", message="Review finished.")
            return ModelTurn(action_type="final_answer", message="done")

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'orch-api.sqlite3'}",
    )
    container = AppContainer(settings, model_gateway=ApiOrchestrationGateway())
    client = TestClient(create_app(container))
    session = asyncio.run(container.run_service.create_session(metadata={"title": "orch-api"}))
    completed_payload = asyncio.run(
        _create_orchestration_and_wait(
            container,
            session_id=session.session_id,
            input_text="Implement the next change.",
            expected_status="completed",
        )
    )
    orchestration_id = completed_payload.orchestration.orchestration_id

    completed = _wait_for_orchestration_status(client, orchestration_id, "completed")
    assert completed["orchestration"]["final_output"] is not None
    assert len(completed["tasks"]) == 3

    events_response = client.get(f"/v1/orchestrations/{orchestration_id}/events")
    assert events_response.status_code == 200
    events = events_response.json()
    assert any(event["event_type"] == "task_started" for event in events)
    assert any(event["event_type"] == "orchestration_completed" for event in events)


def test_api_test_run_endpoints(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    tests_dir = workspace / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_sample.py").write_text(
        "def test_ok():\n    assert 2 * 2 == 4\n",
        encoding="utf-8",
    )

    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test-api.sqlite3'}",
    )
    client = TestClient(create_app(AppContainer(settings)))
    session = client.post("/v1/sessions", json={"metadata": {"title": "test-run"}}).json()

    create_response = client.post(
        "/v1/test/runs",
        json={"session_id": session["session_id"], "target": "tests/test_sample.py", "coverage": False},
    )
    assert create_response.status_code == 201
    payload = create_response.json()
    assert payload["success"] is True
    assert payload["framework"] == "pytest"

    list_response = client.get(f"/v1/test/runs?session_id={session['session_id']}")
    assert list_response.status_code == 200
    assert len(list_response.json()) >= 1

    get_response = client.get(f"/v1/test/runs/{payload['test_run_id']}")
    assert get_response.status_code == 200
    assert get_response.json()["test_run_id"] == payload["test_run_id"]

    output_response = client.get(f"/v1/test/runs/{payload['test_run_id']}/output")
    assert output_response.status_code == 200
    assert "1 passed" in output_response.json()["output"]

    coverage_response = client.get(f"/v1/test/runs/{payload['test_run_id']}/coverage")
    assert coverage_response.status_code == 200
    assert coverage_response.json()["available"] is False


def test_api_run_metrics_endpoint(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("hello metrics\n", encoding="utf-8")
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'metrics-api.sqlite3'}",
    )
    container = AppContainer(
        settings,
        model_gateway=SequenceModelGateway(
            [
                ModelTurn(
                    action_type="tool_use",
                    message="Read file first.",
                    tool_calls=[ToolCall(tool_name="read_file", arguments={"path": "notes.txt"})],
                ),
                ModelTurn(action_type="final_answer", message="done"),
            ]
        ),
    )
    client = TestClient(create_app(container))
    session = asyncio.run(container.run_service.create_session(metadata={"title": "metrics"}))
    run = asyncio.run(
        _create_run_and_wait(
            container,
            RunInput(
                session_id=session.session_id,
                input_text="Read notes.",
                mode=RunMode.AUTO,
            ),
            expected_status="completed",
        )
    )

    response = client.get(f"/v1/runs/{run.run.run_id}/metrics")
    assert response.status_code == 200
    payload = response.json()
    assert payload["run_id"] == run.run.run_id
    assert payload["tool_calls"] >= 1
    assert payload["wall_clock_ms"] >= 0


def test_api_cost_report_endpoint(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'cost-report.sqlite3'}",
        model_name="priced-model",
        model_pricing_json='{"priced-model":{"input_per_million":2.0,"output_per_million":4.0}}',
        budget_alert_cost_usd=0.002,
    )
    container = AppContainer(
        settings,
        model_gateway=SequenceModelGateway(
            [
                ModelTurn(
                    action_type="final_answer",
                    message="done",
                    token_usage=TokenUsage(input_tokens=1000, output_tokens=500),
                )
            ]
        ),
    )
    client = TestClient(create_app(container))
    session = asyncio.run(container.run_service.create_session(metadata={"title": "cost-report"}))
    asyncio.run(
        _create_run_and_wait(
            container,
            RunInput(
                session_id=session.session_id,
                input_text="Run priced task.",
                mode=RunMode.AUTO,
            ),
            expected_status="completed",
        )
    )

    response = client.get(f"/v1/cost/reports?session_id={session.session_id}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["session_id"] == session.session_id
    assert payload["total_runs"] >= 1
    assert payload["total_estimated_cost_usd"] > 0
    assert payload["alert_counts"]["cost_threshold"] >= 1
