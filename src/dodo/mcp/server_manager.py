from __future__ import annotations

from dodo.mcp.client import McpClient
from dodo.core.types import McpServerRecord


class McpServerManager:
    def build_client(self, server: McpServerRecord) -> McpClient:
        return McpClient(server)

    async def list_tools(self, server: McpServerRecord) -> list[dict]:
        client = self.build_client(server)
        return await client.list_tools()

    async def call_tool(self, server: McpServerRecord, name: str, arguments: dict) -> dict:
        client = self.build_client(server)
        return await client.call_tool(name, arguments)
