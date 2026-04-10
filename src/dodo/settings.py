from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DODO_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Dodo"
    environment: str = "development"
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    database_url: str = "sqlite+aiosqlite:///./data/dodo.db"
    runtime_store_backend: str = "memory"
    redis_url: str | None = None
    redis_key_prefix: str = "dodo"
    redis_cache_ttl_seconds: int = 3600
    object_store_root: Path = Path("./data/object_store")
    memory_root: Path = Path("./data/memory")
    workspace_root: Path = Path(".")

    model_base_url: str = "http://localhost:11434/v1"
    model_name: str = "dodo-stub"
    model_api_key: str = "dev-key"
    model_timeout_seconds: float = 60.0
    model_provider: str = "auto"
    model_instruction_role: str = "auto"
    model_response_format: str = "auto"
    model_extra_body_json: str | None = None
    model_pricing_json: str | None = None

    max_loops: int = 12
    max_tool_calls: int = 32
    max_write_calls: int = 8
    token_budget: int = 64_000
    wall_clock_budget_seconds: int = 120
    budget_alert_cost_usd: float = 1.0
    budget_alert_token_ratio: float = 0.8
    budget_alert_wall_clock_ratio: float = 0.8
    read_batch_limit: int = 10
    max_parallel_agents: int = 3
    topic_memory_limit: int = 5
    history_result_limit: int = 5
    search_result_limit: int = 50
    tool_search_result_limit: int = 8
    tool_prompt_compact_threshold: int = 18
    recent_observation_limit: int = 5
    conversation_window_messages: int = 8
    enable_rg_search: bool = True
    session_replay_run_limit: int = 3
    session_replay_event_limit: int = 12
    topic_memory_excerpt_max_lines: int = 32
    topic_memory_excerpt_max_bytes: int = 4 * 1024
    tool_result_persist_threshold_chars: int = 8_000
    tool_result_preview_chars: int = 2_000
    hot_memory_max_lines: int = 200
    hot_memory_max_bytes: int = 25 * 1024
    compact_trigger_chars: int = 24_000
    collapse_trigger_messages: int = 12
    compact_failure_limit: int = 3
    microcompact_threshold_bytes: int = 4_096
    snip_threshold_bytes: int = 1_024

    yolo_shadow_mode: bool = True
    allow_network_write_tools: bool = False
    allow_cross_workspace_writes: bool = False
    git_auto_commit_enabled: bool = True
    git_allow_push: bool = False
    git_allow_branch_create: bool = True
    git_author_name: str = "Dodo"
    git_author_email: str = "dodo@local"
    mcp_local_allowlist_json: str | None = None
    plugin_local_allowlist_json: str | None = None
    plugin_discovery_roots_json: str | None = None
    search_pgvector_dsn: str | None = None
    observability_enabled: bool = True
    sso_enabled: bool = False
    sso_provider: str = "oidc"
    sso_client_id: str | None = None
    sso_client_secret: str | None = None
    sso_auth_url: str | None = None
    sso_token_url: str | None = None
    sso_userinfo_url: str | None = None
    sso_callback_url: str | None = None
    sso_scope: str = "openid profile email"
    sso_username_claim: str = "preferred_username"
    sso_email_claim: str = "email"
    sso_session_ttl_seconds: int = 300
    app_master_key: str | None = None


def clear_settings_cache() -> None:
    get_settings.cache_clear()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    from dodo.config.service import apply_runtime_overrides

    return apply_runtime_overrides(Settings())
