from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dodo.core.types import (
    PluginInstallRecord,
    PluginPermissionRecord,
    PluginRecord,
    PluginSource,
    PluginStatus,
)
from dodo.plugins.discovery import PluginDiscovery
from dodo.plugins.loader import PluginLoader
from dodo.plugins.trust_policy import PluginTrustPolicy
from dodo.storage.repositories import RuntimeStore


class PluginManagerError(RuntimeError):
    pass


class PluginNotFoundError(PluginManagerError):
    pass


class PluginManager:
    def __init__(
        self,
        *,
        runtime_store: RuntimeStore,
        discovery: PluginDiscovery,
        loader: PluginLoader,
        trust_policy: PluginTrustPolicy,
    ) -> None:
        self.runtime_store = runtime_store
        self.discovery = discovery
        self.loader = loader
        self.trust_policy = trust_policy

    async def list_plugins(self, *, discover: bool = True) -> list[dict[str, Any]]:
        if discover:
            await self.discover_local_plugins()
        plugins = await self.runtime_store.list_plugins()
        return [await self._envelope(plugin) for plugin in plugins]

    async def get_plugin(self, plugin_id: str) -> dict[str, Any] | None:
        plugin = await self.runtime_store.get_plugin(plugin_id)
        if plugin is None:
            return None
        return await self._envelope(plugin)

    async def register_plugin(
        self,
        *,
        source: PluginSource,
        manifest_path: str | None = None,
        remote_url: str | None = None,
        name: str | None = None,
        version: str | None = None,
        entrypoint: str | None = None,
        permissions: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        discover_local: bool = False,
    ) -> dict[str, Any]:
        if source == PluginSource.LOCAL:
            if not manifest_path:
                raise PluginManagerError("Local plugin registration requires manifest_path.")
            plugin = await self._upsert_local_plugin(Path(manifest_path), discovered=discover_local)
            return await self._envelope(plugin)

        if not remote_url or not name:
            raise PluginManagerError("Remote plugin registration requires name and remote_url.")
        plugin = PluginRecord(
            name=name,
            source=PluginSource.REMOTE,
            version=version or "0.1.0",
            remote_url=remote_url,
            entrypoint=entrypoint,
            status=PluginStatus.DISABLED,
            trusted=False,
            enabled=False,
            local_allowlisted=False,
            metadata={
                **(metadata or {}),
                "permissions": list(permissions or []),
                "source": "remote_registration",
            },
        )
        await self.runtime_store.save_plugin(plugin)
        await self.runtime_store.save_plugin_install(
            PluginInstallRecord(
                plugin_id=plugin.plugin_id,
                source=plugin.source,
                metadata={"remote_url": remote_url},
            )
        )
        await self._replace_permissions(plugin.plugin_id, permissions or [], granted=False)
        return await self._envelope(plugin)

    async def enable_plugin(
        self,
        plugin_id: str,
        *,
        enabled: bool,
        operator: str,
        granted_permissions: list[str] | None = None,
    ) -> dict[str, Any]:
        plugin = await self.runtime_store.get_plugin(plugin_id)
        if plugin is None:
            raise PluginNotFoundError(f"Unknown plugin: {plugin_id}")
        permissions = await self.runtime_store.list_plugin_permissions(plugin_id)
        permission_names = {item.permission for item in permissions}
        if granted_permissions:
            permission_names.update(granted_permissions)
        await self._replace_permissions(plugin_id, sorted(permission_names), granted=enabled)

        plugin.enabled = enabled
        plugin.updated_at = datetime.now(tz=UTC)
        plugin.metadata = {
            **plugin.metadata,
            "last_enabled_by": operator,
            "last_enabled_at": plugin.updated_at.isoformat(),
        }
        if enabled:
            plugin.trusted = True if plugin.source == PluginSource.REMOTE else (plugin.trusted or plugin.local_allowlisted)
            plugin.status = PluginStatus.ENABLED if (plugin.trusted or plugin.local_allowlisted) else PluginStatus.DISABLED
        else:
            plugin.status = PluginStatus.DISABLED
        await self.runtime_store.save_plugin(plugin)
        return await self._envelope(plugin)

    async def discover_local_plugins(self) -> list[dict[str, Any]]:
        manifests = self.discovery.manifest_paths()
        envelopes: list[dict[str, Any]] = []
        for manifest in manifests:
            plugin = await self._upsert_local_plugin(manifest, discovered=True)
            envelopes.append(await self._envelope(plugin))
        return envelopes

    async def _upsert_local_plugin(self, manifest_path: Path, *, discovered: bool) -> PluginRecord:
        resolved_manifest = manifest_path.expanduser().resolve()
        manifest = self.loader.load_manifest(resolved_manifest)
        existing = await self._find_local_plugin_by_manifest(resolved_manifest)
        plugin = existing or PluginRecord(
            name=manifest.name,
            source=PluginSource.LOCAL,
        )
        plugin.name = manifest.name
        plugin.version = manifest.version
        plugin.manifest_path = str(resolved_manifest)
        plugin.entrypoint = manifest.entrypoint
        plugin.metadata = {
            **manifest.metadata,
            "tools": manifest.tools,
            "permissions": manifest.permissions,
            "discovered": discovered,
        }
        plugin.updated_at = datetime.now(tz=UTC)
        plugin.local_allowlisted = self.trust_policy.is_local_allowlisted(plugin)
        plugin.trusted = plugin.local_allowlisted
        plugin.enabled = plugin.local_allowlisted
        plugin.status = PluginStatus.ENABLED if plugin.local_allowlisted else PluginStatus.DISABLED
        await self.runtime_store.save_plugin(plugin)
        if existing is None:
            await self.runtime_store.save_plugin_install(
                PluginInstallRecord(
                    plugin_id=plugin.plugin_id,
                    source=PluginSource.LOCAL,
                    metadata={"manifest_path": str(resolved_manifest)},
                )
            )
        await self._replace_permissions(
            plugin.plugin_id,
            manifest.permissions,
            granted=plugin.enabled,
        )
        return plugin

    async def _find_local_plugin_by_manifest(self, manifest_path: Path) -> PluginRecord | None:
        for plugin in await self.runtime_store.list_plugins():
            if plugin.manifest_path and Path(plugin.manifest_path).resolve() == manifest_path:
                return plugin
        return None

    async def _replace_permissions(
        self,
        plugin_id: str,
        permissions: list[str],
        *,
        granted: bool,
    ) -> None:
        await self.runtime_store.delete_plugin_permissions(plugin_id)
        for permission in permissions:
            await self.runtime_store.save_plugin_permission(
                PluginPermissionRecord(
                    plugin_id=plugin_id,
                    permission=permission,
                    granted=granted,
                )
            )

    async def _envelope(self, plugin: PluginRecord) -> dict[str, Any]:
        return {
            "plugin": plugin,
            "installs": await self.runtime_store.list_plugin_installs(plugin.plugin_id),
            "permissions": await self.runtime_store.list_plugin_permissions(plugin.plugin_id),
        }
