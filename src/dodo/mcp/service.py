from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from dodo.core.types import McpServerRecord, McpServerStatus, McpServerTransport, McpToolRecord
from dodo.mcp.server_manager import McpServerManager
from dodo.mcp.tool_adapter import McpToolAdapter
from dodo.mcp.trust_policy import McpTrustPolicy
from dodo.storage.repositories import RuntimeStore
from dodo.tools.registry import ToolRegistry


class McpServiceError(RuntimeError):
    pass


class McpServerNotFoundError(McpServiceError):
    pass


class McpService:
    def __init__(
        self,
        *,
        runtime_store: RuntimeStore,
        trust_policy: McpTrustPolicy,
        registry: ToolRegistry | None = None,
        server_manager: McpServerManager | None = None,
    ) -> None:
        self.runtime_store = runtime_store
        self.trust_policy = trust_policy
        self.registry = registry
        self.server_manager = server_manager or McpServerManager()
        self.tool_adapter = McpToolAdapter(self.invoke_tool)

    async def register_server(
        self,
        *,
        name: str,
        transport: McpServerTransport,
        command: str | None = None,
        args: list[str] | None = None,
        url: str | None = None,
        metadata: dict[str, Any] | None = None,
        declared_tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        server = McpServerRecord(
            name=name,
            transport=transport,
            command=command,
            args=args or [],
            url=url,
            metadata=dict(metadata or {}),
        )
        if transport == McpServerTransport.LOCAL:
            server.local_allowlisted = self.trust_policy.is_local_allowlisted(server)
            server.trusted = server.local_allowlisted
            server.status = (
                McpServerStatus.ACTIVE if server.local_allowlisted else McpServerStatus.DISABLED
            )
        else:
            server.status = McpServerStatus.DISABLED
            server.trusted = False
            server.local_allowlisted = False

        await self.runtime_store.save_mcp_server(server)
        tools = await self._sync_tools(
            server,
            declared_tools or [],
            prefer_remote=server.trusted or server.local_allowlisted,
        )
        return {"server": server, "tools": tools}

    async def list_servers(self) -> list[dict[str, Any]]:
        servers = await self.runtime_store.list_mcp_servers()
        envelopes: list[dict[str, Any]] = []
        for server in servers:
            envelopes.append(
                {
                    "server": server,
                    "tools": await self.runtime_store.list_mcp_tools(server.server_id),
                }
            )
        return envelopes

    async def get_server(self, server_id: str) -> dict[str, Any] | None:
        server = await self.runtime_store.get_mcp_server(server_id)
        if server is None:
            return None
        return {
            "server": server,
            "tools": await self.runtime_store.list_mcp_tools(server_id),
        }

    async def reload_server(self, server_id: str) -> dict[str, Any]:
        envelope = await self.get_server(server_id)
        if envelope is None:
            raise McpServerNotFoundError(f"Unknown MCP server: {server_id}")
        server: McpServerRecord = envelope["server"]
        metadata = dict(server.metadata)
        metadata["reload_count"] = int(metadata.get("reload_count", 0)) + 1
        metadata["last_reloaded_at"] = datetime.now(tz=UTC).isoformat()
        server.updated_at = datetime.now(tz=UTC)
        server.metadata = metadata
        if server.transport == McpServerTransport.LOCAL and self.trust_policy.is_local_allowlisted(server):
            server.local_allowlisted = True
            server.trusted = True
            server.status = McpServerStatus.ACTIVE
        elif server.transport == McpServerTransport.REMOTE and server.trusted:
            server.status = McpServerStatus.ACTIVE
        await self.runtime_store.save_mcp_server(server)
        tools = await self._sync_tools(server, self._declared_tools(server), prefer_remote=True)
        return {"server": server, "tools": tools}

    async def trust_server(
        self,
        server_id: str,
        *,
        trusted: bool,
        operator: str,
        scopes: list[str] | None = None,
    ) -> dict[str, Any]:
        envelope = await self.get_server(server_id)
        if envelope is None:
            raise McpServerNotFoundError(f"Unknown MCP server: {server_id}")
        server: McpServerRecord = envelope["server"]
        metadata = dict(server.metadata)
        metadata["trust"] = {
            "operator": operator,
            "scopes": list(scopes or []),
            "updated_at": datetime.now(tz=UTC).isoformat(),
        }
        server.trusted = trusted or server.local_allowlisted
        server.status = McpServerStatus.ACTIVE if server.trusted else McpServerStatus.DISABLED
        server.updated_at = datetime.now(tz=UTC)
        server.metadata = metadata
        await self.runtime_store.save_mcp_server(server)

        tools = await self.runtime_store.list_mcp_tools(server_id)
        for tool in tools:
            tool.enabled = server.trusted
            tool.updated_at = datetime.now(tz=UTC)
            await self.runtime_store.save_mcp_tool(tool)
        return {"server": server, "tools": await self.runtime_store.list_mcp_tools(server_id)}

    async def delete_server(self, server_id: str) -> None:
        existing = await self.runtime_store.list_mcp_tools(server_id)
        for tool in existing:
            if self.registry is not None:
                self.registry.unregister(tool.name)
        await self.runtime_store.delete_mcp_server(server_id)

    async def invoke_tool(self, server_id: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        server = await self.runtime_store.get_mcp_server(server_id)
        if server is None:
            raise McpServerNotFoundError(f"Unknown MCP server: {server_id}")
        if not server.trusted and not server.local_allowlisted:
            raise McpServiceError(f"MCP server {server.name} is not trusted.")
        return await self.server_manager.call_tool(server, tool_name, arguments)

    async def _sync_tools(
        self,
        server: McpServerRecord,
        declared_tools: list[dict[str, Any]],
        *,
        prefer_remote: bool = False,
    ) -> list[McpToolRecord]:
        remote_tools: list[dict[str, Any]] = []
        if prefer_remote and server.trusted:
            try:
                remote_tools = await self.server_manager.list_tools(server)
            except Exception as exc:
                if not declared_tools:
                    server.status = McpServerStatus.ERROR
                server.metadata = {
                    **server.metadata,
                    "last_error": str(exc),
                }
                await self.runtime_store.save_mcp_server(server)
        tool_specs = remote_tools or declared_tools
        if tool_specs and server.status == McpServerStatus.ERROR and (server.trusted or server.local_allowlisted):
            server.status = McpServerStatus.ACTIVE
            await self.runtime_store.save_mcp_server(server)
        return await self._replace_tools(server, tool_specs)

    async def _replace_tools(
        self,
        server: McpServerRecord,
        declared_tools: list[dict[str, Any]],
    ) -> list[McpToolRecord]:
        existing = await self.runtime_store.list_mcp_tools(server.server_id)
        for tool in existing:
            if self.registry is not None:
                self.registry.unregister(tool.name)
        await self.runtime_store.delete_mcp_tools(server.server_id)
        tools: list[McpToolRecord] = []
        for item in declared_tools:
            original_name = str(item.get("name") or "unnamed_tool")
            tool_name = f"mcp.{server.name}.{original_name}"
            tool = McpToolRecord(
                server_id=server.server_id,
                name=tool_name,
                description=str(item.get("description") or ""),
                input_schema=dict(item.get("input_schema") or {}),
                requires_approval=bool(item.get("requires_approval", True)),
                enabled=server.trusted,
                metadata={
                    **dict(item.get("metadata") or {}),
                    "mcp_name": original_name,
                },
            )
            await self.runtime_store.save_mcp_tool(tool)
            if self.registry is not None:
                self.registry.register(self.tool_adapter.to_tool(tool))
            tools.append(tool)
        return tools

    def _declared_tools(self, server: McpServerRecord) -> list[dict[str, Any]]:
        declared = server.metadata.get("declared_tools")
        if isinstance(declared, list):
            return [dict(item) for item in declared if isinstance(item, dict)]
        return []
