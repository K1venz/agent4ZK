from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import secrets
from urllib.parse import urlencode

import httpx

from dodo.auth.service import AuthService
from dodo.settings import Settings


class SsoServiceError(RuntimeError):
    pass


class SsoService:
    def __init__(self, settings: Settings, auth_service: AuthService) -> None:
        self.settings = settings
        self.auth_service = auth_service
        self._sessions: dict[str, dict[str, object]] = {}

    def status(self) -> dict[str, object]:
        configured = all(
            [
                self.settings.sso_client_id,
                self.settings.sso_auth_url,
                self.settings.sso_token_url,
                self.settings.sso_userinfo_url,
                self.settings.sso_callback_url,
            ]
        )
        return {
            "enabled": self.settings.sso_enabled,
            "provider": self.settings.sso_provider,
            "configured": configured,
            "callback_url": self.settings.sso_callback_url,
            "scope": self.settings.sso_scope,
        }

    def start(self) -> dict[str, object]:
        status = self.status()
        if not status["enabled"]:
            return {
                **status,
                "state": None,
                "auth_url": None,
                "mode": "disabled",
            }
        if not status["configured"]:
            return {
                **status,
                "state": None,
                "auth_url": None,
                "mode": "unconfigured",
            }
        state = secrets.token_urlsafe(18)
        verifier = self._new_pkce_verifier()
        challenge = self._pkce_challenge(verifier)
        params = urlencode(
            {
                "client_id": self.settings.sso_client_id,
                "redirect_uri": self.settings.sso_callback_url,
                "response_type": "code",
                "scope": self.settings.sso_scope,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        now = datetime.now(tz=UTC)
        self._sessions[state] = {
            "state": state,
            "status": "pending",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=self.settings.sso_session_ttl_seconds)).isoformat(),
            "auth_url": f"{self.settings.sso_auth_url}?{params}",
            "provider": self.settings.sso_provider,
            "message": "Waiting for browser callback.",
            "pkce_verifier": verifier,
        }
        return {
            **status,
            "state": state,
            "auth_url": f"{self.settings.sso_auth_url}?{params}",
            "mode": "ready",
        }

    async def get_session(self, state: str) -> dict[str, object]:
        session = self._sessions.get(state)
        if session is None:
            raise SsoServiceError("Unknown SSO session.")
        self._expire_if_needed(session)
        return dict(session)

    async def callback(self, *, code: str | None, state: str | None) -> dict[str, object]:
        status = self.status()
        if not status["enabled"]:
            return {
                **status,
                "mode": "disabled",
                "message": "SSO is disabled.",
            }
        if not status["configured"]:
            return {
                **status,
                "mode": "unconfigured",
                "message": "SSO provider is not configured.",
            }
        if not code or not state:
            raise SsoServiceError("Missing SSO callback code or state.")
        session = self._sessions.get(state)
        if session is None:
            raise SsoServiceError("Unknown SSO session.")
        self._expire_if_needed(session)
        if session.get("status") == "expired":
            raise SsoServiceError("SSO session expired.")

        try:
            token_payload = await self._exchange_code(code, state=state)
            access_token = str(token_payload.get("access_token") or "")
            if not access_token:
                raise SsoServiceError("SSO token response did not include an access token.")
            userinfo = await self._fetch_userinfo(access_token)
            username = self._derive_username(userinfo)
            if not username:
                raise SsoServiceError("SSO userinfo did not include a usable username.")
            user = await self.auth_service.bootstrap_local_user(username, role="developer")
            token, plain = await self.auth_service.issue_token(
                user.user_id,
                name=f"sso-{self.settings.sso_provider}",
            )
            session.update(
                {
                    "status": "completed",
                    "updated_at": datetime.now(tz=UTC).isoformat(),
                    "message": "SSO sign-in completed.",
                    "username": user.username,
                    "user_id": user.user_id,
                    "token_id": token.token_id,
                    "plain_text_token": plain,
                    "userinfo": {
                        "username": username,
                        "email": userinfo.get(self.settings.sso_email_claim),
                    },
                }
            )
        except Exception as exc:
            session.update(
                {
                    "status": "failed",
                    "updated_at": datetime.now(tz=UTC).isoformat(),
                    "message": str(exc),
                }
            )
            if isinstance(exc, SsoServiceError):
                raise
            raise SsoServiceError(str(exc)) from exc

        return {
            **status,
            "mode": "completed",
            "message": "SSO callback processed. Return to the desktop app to finish sign-in.",
            "state": state,
        }

    async def _exchange_code(self, code: str, *, state: str) -> dict[str, object]:
        session = self._sessions.get(state)
        verifier = session.get("pkce_verifier") if session is not None else None
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": self.settings.sso_client_id,
            "redirect_uri": self.settings.sso_callback_url,
        }
        if isinstance(verifier, str) and verifier:
            payload["code_verifier"] = verifier
        if self.settings.sso_client_secret:
            payload["client_secret"] = self.settings.sso_client_secret
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                str(self.settings.sso_token_url),
                data=payload,
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            return response.json()

    async def _fetch_userinfo(self, access_token: str) -> dict[str, object]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.get(
                str(self.settings.sso_userinfo_url),
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
            return response.json()

    def _derive_username(self, userinfo: dict[str, object]) -> str | None:
        for key in (
            self.settings.sso_username_claim,
            self.settings.sso_email_claim,
            "preferred_username",
            "email",
            "sub",
        ):
            value = userinfo.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    def _expire_if_needed(self, session: dict[str, object]) -> None:
        expires_at = session.get("expires_at")
        if not isinstance(expires_at, str):
            return
        try:
            expires = datetime.fromisoformat(expires_at)
        except ValueError:
            return
        if expires <= datetime.now(tz=UTC) and session.get("status") == "pending":
            session.update(
                {
                    "status": "expired",
                    "updated_at": datetime.now(tz=UTC).isoformat(),
                    "message": "SSO session expired.",
                }
            )

    def _new_pkce_verifier(self) -> str:
        # RFC 7636 allows 43-128 characters; urlsafe(64) keeps us comfortably inside.
        return secrets.token_urlsafe(64)

    def _pkce_challenge(self, verifier: str) -> str:
        digest = sha256(verifier.encode("utf-8")).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
