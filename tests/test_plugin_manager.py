from __future__ import annotations

import json
from pathlib import Path

import pytest

from dodo.core.container import AppContainer
from dodo.core.types import PluginSource, PluginStatus
from dodo.settings import Settings


def _write_local_plugin_manifest(root: Path, name: str = "local-helper") -> Path:
    plugin_dir = root / ".dodo" / "plugins" / name
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(
        json.dumps(
            {
                "name": name,
                "version": "0.3.0",
                "entrypoint": "index.py",
                "permissions": ["workspace.read", "git.read"],
                "tools": [{"name": "helper.search"}],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return manifest_path


@pytest.mark.asyncio
async def test_plugin_manager_discovers_local_allowlisted_plugin(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    _write_local_plugin_manifest(workspace)

    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'plugins.sqlite3'}",
        plugin_local_allowlist_json='["local-helper"]',
    )
    container = AppContainer(settings)

    plugins = await container.plugin_manager.list_plugins(discover=True)
    assert len(plugins) == 1
    plugin = plugins[0]["plugin"]
    assert plugin.source == PluginSource.LOCAL
    assert plugin.local_allowlisted is True
    assert plugin.enabled is True
    assert plugin.status == PluginStatus.ENABLED
    assert len(plugins[0]["permissions"]) == 2
    assert len(plugins[0]["installs"]) == 1


@pytest.mark.asyncio
async def test_plugin_manager_registers_and_enables_remote_plugin(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)

    settings = Settings(
        workspace_root=workspace,
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'remote-plugins.sqlite3'}",
    )
    container = AppContainer(settings)

    envelope = await container.plugin_manager.register_plugin(
        source=PluginSource.REMOTE,
        name="remote-helper",
        remote_url="https://example.com/plugins/remote-helper.json",
        permissions=["network.read"],
        metadata={"publisher": "example"},
    )
    plugin = envelope["plugin"]
    assert plugin.source == PluginSource.REMOTE
    assert plugin.enabled is False
    assert plugin.trusted is False

    enabled = await container.plugin_manager.enable_plugin(
        plugin.plugin_id,
        enabled=True,
        operator="tester",
        granted_permissions=["network.read"],
    )
    assert enabled["plugin"].enabled is True
    assert enabled["plugin"].trusted is True
    assert enabled["plugin"].status == PluginStatus.ENABLED
    assert enabled["permissions"][0].granted is True
