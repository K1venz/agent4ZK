from __future__ import annotations

import base64
import copy
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from dodo.settings import Settings

SENSITIVE_KEY_RE = re.compile(r"(key|secret|token|password|private|credential|auth)", re.IGNORECASE)
SECRET_SENTINEL_PREFIX = "DODO_ENCRYPTED::"


class ConfigServiceError(RuntimeError):
    """Raised when project configuration cannot be loaded or saved."""


class EnvServiceError(RuntimeError):
    """Raised when environment variables cannot be managed safely."""


@dataclass(slots=True)
class EnvEntry:
    key: str
    value: str | None
    is_sensitive: bool
    is_encrypted: bool
    source: str
    updated_at: str | None = None

    def to_dict(self, *, reveal: bool = False) -> dict[str, Any]:
        value = self.value if reveal or not self.is_sensitive else mask_secret(self.value or "")
        return {
            "key": self.key,
            "value": value,
            "is_sensitive": self.is_sensitive,
            "is_encrypted": self.is_encrypted,
            "source": self.source,
            "updated_at": self.updated_at,
        }


class ConfigService:
    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = workspace_root.resolve()
        self.state_dir = self.workspace_root / ".dodo"
        self.dodorc_path = self.workspace_root / ".dodorc"
        self.config_path = self.state_dir / "config.json"
        self.version_log_path = self.state_dir / "project_config_versions.jsonl"

    def load_project_config(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for path in (self.dodorc_path, self.config_path):
            if not path.exists():
                continue
            payload = self._load_json_file(path)
            if not isinstance(payload, dict):
                raise ConfigServiceError(f"Project config file must be a JSON object: {path}")
            merged = deep_merge_dicts(merged, payload)
        return merged

    def save_project_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ConfigServiceError("Project config payload must be a JSON object.")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        merged = deep_merge_dicts(self.load_project_config(), payload)
        self.config_path.write_text(
            json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        self._append_version_log(self.version_log_path, merged)
        return merged

    def version(self) -> dict[str, Any]:
        payload = self.load_project_config()
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return {
            "hash": sha256(serialized.encode("utf-8")).hexdigest(),
            "config_path": str(self.config_path),
            "has_dodorc": self.dodorc_path.exists(),
            "updated_at": self.config_path.stat().st_mtime if self.config_path.exists() else None,
        }

    def settings_overrides(self) -> dict[str, Any]:
        payload = self.load_project_config()
        overrides: dict[str, Any] = {}

        runtime = payload.get("runtime", {})
        if isinstance(runtime, dict):
            mapping = {
                "max_loops": "max_loops",
                "max_tool_calls": "max_tool_calls",
                "max_write_calls": "max_write_calls",
                "read_batch_limit": "read_batch_limit",
                "wall_clock_budget_seconds": "wall_clock_budget_seconds",
                "token_budget": "token_budget",
                "search_result_limit": "search_result_limit",
                "budget_alert_cost_usd": "budget_alert_cost_usd",
                "budget_alert_token_ratio": "budget_alert_token_ratio",
                "budget_alert_wall_clock_ratio": "budget_alert_wall_clock_ratio",
            }
            for source_key, target_key in mapping.items():
                if source_key in runtime:
                    overrides[target_key] = runtime[source_key]

        preferences = payload.get("preferences", {})
        if isinstance(preferences, dict):
            if "auto_commit" in preferences:
                overrides["git_auto_commit_enabled"] = bool(preferences["auto_commit"])
            if "allow_push" in preferences:
                overrides["git_allow_push"] = bool(preferences["allow_push"])
            if "allow_branch_create" in preferences:
                overrides["git_allow_branch_create"] = bool(preferences["allow_branch_create"])

        model = payload.get("model", {})
        if isinstance(model, dict):
            for source_key, target_key in {
                "name": "model_name",
                "provider": "model_provider",
                "base_url": "model_base_url",
                "instruction_role": "model_instruction_role",
                "response_format": "model_response_format",
                "pricing_json": "model_pricing_json",
            }.items():
                if source_key in model:
                    overrides[target_key] = model[source_key]

        return overrides

    def _load_json_file(self, path: Path) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigServiceError(f"Invalid JSON in {path}: {exc}") from exc

    def _append_version_log(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "recorded_at": datetime.now(tz=UTC).isoformat(),
            "payload": payload,
        }
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False))
            handle.write("\n")


class EnvService:
    def __init__(self, workspace_root: Path, *, app_master_key: str | None = None) -> None:
        self.workspace_root = workspace_root.resolve()
        self.state_dir = self.workspace_root / ".dodo"
        self.env_path = self.workspace_root / ".env"
        self.master_key_path = self.state_dir / "master.key"
        self.secret_path = self.state_dir / "env.secrets.json"
        self.audit_path = self.state_dir / "env_audits.jsonl"
        self._configured_master_key = app_master_key

    def ensure_master_key(self) -> str:
        resolved = load_app_master_key(self.workspace_root, configured_key=self._configured_master_key)
        if resolved:
            return resolved
        self.state_dir.mkdir(parents=True, exist_ok=True)
        generated = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("utf-8")
        self.master_key_path.write_text(generated, encoding="utf-8")
        os.chmod(self.master_key_path, 0o600)
        return generated

    def list_entries(self, *, reveal: bool = False) -> list[dict[str, Any]]:
        env_map = self._load_env_map()
        secret_store = self._load_secret_store()
        keys = sorted(set(env_map) | set(secret_store.get("entries", {})))
        entries: list[dict[str, Any]] = []
        for key in keys:
            secret_entry = secret_store.get("entries", {}).get(key)
            if secret_entry is not None:
                value = self._decrypt_secret_entry(secret_entry)
                entries.append(
                    EnvEntry(
                        key=key,
                        value=value,
                        is_sensitive=True,
                        is_encrypted=True,
                        source="encrypted_store",
                        updated_at=secret_entry.get("updated_at"),
                    ).to_dict(reveal=reveal)
                )
                continue
            value = env_map.get(key)
            entries.append(
                EnvEntry(
                    key=key,
                    value=value,
                    is_sensitive=is_sensitive_key(key),
                    is_encrypted=False,
                    source=".env",
                    updated_at=None,
                ).to_dict(reveal=reveal)
            )
        return entries

    def get_entry(self, key: str, *, reveal: bool = False) -> dict[str, Any]:
        env_map = self._load_env_map()
        secret_store = self._load_secret_store()
        if key in secret_store.get("entries", {}):
            secret_entry = secret_store["entries"][key]
            value = self._decrypt_secret_entry(secret_entry)
            return EnvEntry(
                key=key,
                value=value,
                is_sensitive=True,
                is_encrypted=True,
                source="encrypted_store",
                updated_at=secret_entry.get("updated_at"),
            ).to_dict(reveal=reveal)
        if key not in env_map:
            raise EnvServiceError(f"Unknown environment key: {key}")
        value = env_map[key]
        return EnvEntry(
            key=key,
            value=value,
            is_sensitive=is_sensitive_key(key),
            is_encrypted=False,
            source=".env",
        ).to_dict(reveal=reveal)

    def set_entry(self, key: str, value: str, *, sensitive: bool | None = None) -> dict[str, Any]:
        normalized = key.strip()
        if not normalized:
            raise EnvServiceError("Environment key is required.")
        is_sensitive = is_sensitive_key(normalized) if sensitive is None else sensitive
        env_map = self._load_env_map()
        secret_store = self._load_secret_store()

        if is_sensitive:
            master_key = self.ensure_master_key()
            encrypted = encrypt_secret(master_key, value)
            secret_store.setdefault("entries", {})[normalized] = {
                "ciphertext": encrypted,
                "updated_at": datetime.now(tz=UTC).isoformat(),
            }
            env_map[normalized] = f"{SECRET_SENTINEL_PREFIX}{normalized}"
            self._save_secret_store(secret_store)
        else:
            env_map[normalized] = value
            if normalized in secret_store.get("entries", {}):
                secret_store["entries"].pop(normalized, None)
                self._save_secret_store(secret_store)
        self._save_env_map(env_map)
        self._append_audit("set", normalized, is_sensitive=is_sensitive)
        return self.get_entry(normalized, reveal=False)

    def delete_entry(self, key: str) -> None:
        env_map = self._load_env_map()
        secret_store = self._load_secret_store()
        found = False
        if key in env_map:
            env_map.pop(key, None)
            found = True
        if key in secret_store.get("entries", {}):
            secret_store["entries"].pop(key, None)
            self._save_secret_store(secret_store)
            found = True
        if not found:
            raise EnvServiceError(f"Unknown environment key: {key}")
        self._save_env_map(env_map)
        self._append_audit("delete", key, is_sensitive=False)

    def settings_overrides(self) -> dict[str, Any]:
        secret_store = self._load_secret_store()
        resolved: dict[str, Any] = {}
        for key, entry in secret_store.get("entries", {}).items():
            value = self._decrypt_secret_entry(entry)
            if key.startswith("DODO_"):
                resolved[key[5:].lower()] = value
        return resolved

    def _load_env_map(self) -> dict[str, str]:
        if not self.env_path.exists():
            return {}
        entries: dict[str, str] = {}
        for raw_line in self.env_path.read_text(encoding="utf-8").splitlines():
            parsed = parse_env_line(raw_line)
            if parsed is None:
                continue
            key, value = parsed
            entries[key] = value
        return entries

    def _save_env_map(self, env_map: dict[str, str]) -> None:
        lines = [f"{key}={format_env_value(value)}" for key, value in sorted(env_map.items())]
        self.env_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    def _load_secret_store(self) -> dict[str, Any]:
        if not self.secret_path.exists():
            return {"version": 1, "entries": {}}
        try:
            payload = json.loads(self.secret_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise EnvServiceError(f"Invalid env secret store: {self.secret_path}") from exc
        if not isinstance(payload, dict):
            raise EnvServiceError("Env secret store must be a JSON object.")
        payload.setdefault("entries", {})
        return payload

    def _save_secret_store(self, payload: dict[str, Any]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.secret_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _decrypt_secret_entry(self, entry: dict[str, Any]) -> str:
        master_key = self.ensure_master_key()
        ciphertext = str(entry.get("ciphertext", ""))
        return decrypt_secret(master_key, ciphertext)

    def _append_audit(self, action: str, key: str, *, is_sensitive: bool) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "recorded_at": datetime.now(tz=UTC).isoformat(),
            "action": action,
            "key": key,
            "is_sensitive": is_sensitive,
        }
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False))
            handle.write("\n")


def apply_runtime_overrides(base_settings: Settings) -> Settings:
    config_service = ConfigService(base_settings.workspace_root)
    resolved_master_key = load_app_master_key(
        base_settings.workspace_root,
        configured_key=base_settings.app_master_key,
    )
    env_service = EnvService(
        base_settings.workspace_root,
        app_master_key=resolved_master_key,
    )
    merged = base_settings.model_dump(mode="python")
    merged.update(config_service.settings_overrides())
    merged.update(env_service.settings_overrides())
    merged["app_master_key"] = resolved_master_key
    return base_settings.model_validate(merged)


def load_app_master_key(workspace_root: Path, *, configured_key: str | None = None) -> str | None:
    if configured_key:
        return configured_key
    master_key_path = workspace_root.resolve() / ".dodo" / "master.key"
    if master_key_path.exists():
        return master_key_path.read_text(encoding="utf-8").strip() or None
    return None


def deep_merge_dicts(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in overlay.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = deep_merge_dicts(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def is_sensitive_key(key: str) -> bool:
    return bool(SENSITIVE_KEY_RE.search(key))


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 4:
        return "*" * len(value)
    return f"{value[:2]}{'*' * max(4, len(value) - 4)}{value[-2:]}"


def parse_env_line(raw_line: str) -> tuple[str, str] | None:
    line = raw_line.strip()
    if not line or line.startswith("#"):
        return None
    if line.startswith("export "):
        line = line[len("export ") :]
    if "=" not in line:
        return None
    key, value = line.split("=", 1)
    key = key.strip()
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        value = value[1:-1]
    return key, value


def format_env_value(value: str) -> str:
    if not value:
        return '""'
    if re.search(r"\s|#|\"|'|\$", value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def encrypt_secret(master_key: str, plaintext: str) -> str:
    key_bytes = sha256(master_key.encode("utf-8")).digest()
    nonce = secrets.token_bytes(16)
    plaintext_bytes = plaintext.encode("utf-8")
    keystream = _derive_keystream(key_bytes, nonce, len(plaintext_bytes))
    ciphertext = bytes(left ^ right for left, right in zip(plaintext_bytes, keystream))
    tag = hmac.new(key_bytes, nonce + ciphertext, sha256).digest()
    payload = base64.urlsafe_b64encode(nonce + tag + ciphertext).decode("utf-8")
    return f"dodoenc:v1:{payload}"


def decrypt_secret(master_key: str, payload: str) -> str:
    prefix = "dodoenc:v1:"
    if not payload.startswith(prefix):
        raise EnvServiceError("Unsupported encrypted secret format.")
    raw = base64.urlsafe_b64decode(payload[len(prefix) :].encode("utf-8"))
    nonce = raw[:16]
    tag = raw[16:48]
    ciphertext = raw[48:]
    key_bytes = sha256(master_key.encode("utf-8")).digest()
    expected = hmac.new(key_bytes, nonce + ciphertext, sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise EnvServiceError("Encrypted secret integrity check failed.")
    keystream = _derive_keystream(key_bytes, nonce, len(ciphertext))
    plaintext = bytes(left ^ right for left, right in zip(ciphertext, keystream))
    return plaintext.decode("utf-8")


def _derive_keystream(key_bytes: bytes, nonce: bytes, length: int) -> bytes:
    output = bytearray()
    counter = 0
    while len(output) < length:
        block = hmac.new(
            key_bytes,
            nonce + counter.to_bytes(4, "big"),
            sha256,
        ).digest()
        output.extend(block)
        counter += 1
    return bytes(output[:length])
