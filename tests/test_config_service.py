from __future__ import annotations

from pathlib import Path

from dodo.config.service import ConfigService, EnvService, apply_runtime_overrides
from dodo.settings import Settings


def test_project_config_overrides_runtime_settings(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    service = ConfigService(workspace)
    service.save_project_config(
        {
            "runtime": {
                "max_loops": 4,
                "read_batch_limit": 3,
            },
            "preferences": {
                "auto_commit": False,
                "allow_branch_create": False,
            },
        }
    )

    settings = apply_runtime_overrides(
        Settings(
            workspace_root=workspace,
            git_auto_commit_enabled=True,
            git_allow_branch_create=True,
        )
    )

    assert settings.max_loops == 4
    assert settings.read_batch_limit == 3
    assert settings.git_auto_commit_enabled is False
    assert settings.git_allow_branch_create is False


def test_env_service_encrypts_sensitive_entries_and_overrides_settings(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    service = EnvService(workspace)

    entry = service.set_entry("DODO_MODEL_API_KEY", "super-secret-value", sensitive=True)
    listed = service.get_entry("DODO_MODEL_API_KEY", reveal=False)
    revealed = service.get_entry("DODO_MODEL_API_KEY", reveal=True)
    settings = apply_runtime_overrides(
        Settings(
            workspace_root=workspace,
            model_api_key="dev-key",
        )
    )

    assert entry["is_encrypted"] is True
    assert listed["value"] != "super-secret-value"
    assert revealed["value"] == "super-secret-value"
    assert settings.model_api_key == "super-secret-value"
    assert settings.app_master_key is not None
