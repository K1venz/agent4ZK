from __future__ import annotations

import pytest
from fastapi import Request

from dodo.auth.service import AuthPermissionError
from dodo.core.container import AppContainer
from dodo.settings import Settings


def _request_with_headers(headers: dict[str, str]) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(key.lower().encode("utf-8"), value.encode("utf-8")) for key, value in headers.items()],
    }
    return Request(scope)


@pytest.mark.asyncio
async def test_auth_service_bootstrap_issue_token_and_enforce_permissions(tmp_path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'auth.sqlite3'}",
    )
    container = AppContainer(settings)

    viewer = await container.auth_service.bootstrap_local_user("viewer-user", role="viewer")
    _token_record, plain = await container.auth_service.issue_token(viewer.user_id, name="viewer-token")

    actor = await container.auth_service.resolve_actor(_request_with_headers({"x-dodo-token": plain}))
    assert actor.user.user_id == viewer.user_id
    assert actor.can("search.read") is True

    with pytest.raises(AuthPermissionError):
        await container.auth_service.require_permission(
            _request_with_headers({"x-dodo-token": plain}),
            "plugins.write",
        )
