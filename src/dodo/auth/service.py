from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from fastapi import Request

from dodo.core.types import ApiTokenRecord, AuthUserRecord
from dodo.storage.repositories import RuntimeStore


ROLE_PERMISSIONS = {
    "admin": {"*"},
    "developer": {
        "runs.read",
        "runs.write",
        "plugins.read",
        "plugins.write",
        "mcp.read",
        "mcp.write",
        "search.read",
        "search.write",
        "images.read",
        "images.write",
        "metrics.read",
    },
    "viewer": {"runs.read", "plugins.read", "mcp.read", "search.read", "images.read", "metrics.read"},
}


class AuthServiceError(RuntimeError):
    pass


class AuthPermissionError(AuthServiceError):
    pass


@dataclass(slots=True)
class Actor:
    user: AuthUserRecord
    token: ApiTokenRecord | None = None

    @property
    def permissions(self) -> set[str]:
        return set(ROLE_PERMISSIONS.get(self.user.role, set()))

    def can(self, permission: str) -> bool:
        permissions = self.permissions
        return "*" in permissions or permission in permissions


class AuthService:
    def __init__(self, runtime_store: RuntimeStore) -> None:
        self.runtime_store = runtime_store

    async def bootstrap_local_user(self, username: str, *, role: str = "admin") -> AuthUserRecord:
        existing = await self.runtime_store.get_user_by_username(username)
        if existing is not None:
            return existing
        user = AuthUserRecord(username=username, role=role)
        await self.runtime_store.save_user(user)
        return user

    async def issue_token(self, user_id: str, *, name: str) -> tuple[ApiTokenRecord, str]:
        user = await self.runtime_store.get_user(user_id)
        if user is None:
            raise AuthServiceError(f"Unknown user_id: {user_id}")
        plain = f"dodo_{secrets.token_urlsafe(24)}"
        token = ApiTokenRecord(
            user_id=user_id,
            name=name,
            token_hash=self._hash_token(plain),
        )
        await self.runtime_store.save_api_token(token)
        return token, plain

    async def resolve_actor(self, request: Request | None = None) -> Actor:
        token_header = request.headers.get("x-dodo-token") if request is not None else None
        if token_header:
            token = await self.runtime_store.get_api_token_by_hash(self._hash_token(token_header))
            if token is not None and token.revoked_at is None:
                user = await self.runtime_store.get_user(token.user_id)
                if user is not None and user.is_active:
                    token.last_used_at = datetime.now(tz=UTC)
                    await self.runtime_store.save_api_token(token)
                    return Actor(user=user, token=token)

        username = request.headers.get("x-dodo-user") if request is not None else None
        if username:
            user = await self.runtime_store.get_user_by_username(username)
            if user is not None and user.is_active:
                return Actor(user=user)

        users = await self.runtime_store.list_users()
        if users:
            admin = next((item for item in users if item.role == "admin" and item.is_active), None)
            if admin is not None:
                return Actor(user=admin)
            return Actor(user=users[0])

        bootstrap = await self.bootstrap_local_user("local-admin", role="admin")
        return Actor(user=bootstrap)

    async def require_permission(self, request: Request, permission: str) -> Actor:
        actor = await self.resolve_actor(request)
        if not actor.can(permission):
            raise AuthPermissionError(f"Permission denied: {permission}")
        return actor

    async def list_users(self) -> list[AuthUserRecord]:
        return await self.runtime_store.list_users()

    async def list_tokens(self, user_id: str) -> list[ApiTokenRecord]:
        return await self.runtime_store.list_api_tokens(user_id)

    async def get_preferences(self, user_id: str, *, workspace_scope: str | None = None) -> dict[str, Any]:
        user = await self.runtime_store.get_user(user_id)
        if user is None:
            raise AuthServiceError(f"Unknown user_id: {user_id}")
        root = user.metadata.get("preferences", {})
        if not isinstance(root, dict):
            return {}
        global_preferences = root.get("global", {})
        workspace_preferences = {}
        scope_key = self._normalize_workspace_scope(workspace_scope)
        workspaces = root.get("workspaces", {})
        if (
            scope_key
            and isinstance(workspaces, dict)
            and isinstance(workspaces.get(scope_key), dict)
        ):
            workspace_preferences = workspaces[scope_key]
        if not isinstance(global_preferences, dict):
            global_preferences = {}
        return {
            **global_preferences,
            **workspace_preferences,
        }

    async def update_preferences(
        self,
        user_id: str,
        payload: dict[str, Any],
        *,
        workspace_scope: str | None = None,
    ) -> dict[str, Any]:
        user = await self.runtime_store.get_user(user_id)
        if user is None:
            raise AuthServiceError(f"Unknown user_id: {user_id}")
        current = user.metadata.get("preferences", {})
        if not isinstance(current, dict):
            current = {}
        global_preferences = current.get("global", {})
        if not isinstance(global_preferences, dict):
            global_preferences = {}
        workspace_bucket = current.get("workspaces", {})
        if not isinstance(workspace_bucket, dict):
            workspace_bucket = {}

        scope_key = self._normalize_workspace_scope(workspace_scope)
        if scope_key:
            current_preferences = workspace_bucket.get(scope_key, {})
            if not isinstance(current_preferences, dict):
                current_preferences = {}
            next_preferences = {**current_preferences, **payload}
            workspace_bucket = {
                **workspace_bucket,
                scope_key: next_preferences,
            }
        else:
            next_preferences = {**global_preferences, **payload}
            global_preferences = next_preferences

        user.metadata = {
            **user.metadata,
            "preferences": {
                "global": global_preferences,
                "workspaces": workspace_bucket,
            },
        }
        user.updated_at = datetime.now(tz=UTC)
        await self.runtime_store.save_user(user)
        if scope_key:
            return {
                **global_preferences,
                **next_preferences,
            }
        return next_preferences

    def _hash_token(self, value: str) -> str:
        return sha256(value.encode("utf-8")).hexdigest()

    def _normalize_workspace_scope(self, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None
