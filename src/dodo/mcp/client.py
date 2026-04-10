from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from dodo.core.types import McpServerRecord
from dodo.core.types import McpServerTransport


class McpClientError(RuntimeError):
    pass


class McpClient:
    def __init__(self, server: McpServerRecord) -> None:
        self.server = server

    async def ping(self) -> dict[str, str]:
        await self._request("initialize", {"clientInfo": {"name": "dodo", "version": "0.1.0"}})
        return {"status": "ok", "server_id": self.server.server_id}

    async def list_tools(self) -> list[dict[str, Any]]:
        payload = await self._request("tools/list", {})
        tools = payload.get("tools", [])
        return [dict(item) for item in tools if isinstance(item, dict)]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._request("tools/call", {"name": name, "arguments": arguments})

    async def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self.server.transport == McpServerTransport.REMOTE:
            return await self._request_http(method, params)
        return await self._request_stdio(method, params)

    async def _request_http(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.server.url:
            raise McpClientError("Remote MCP server missing URL.")
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        }
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(self.server.url, json=body)
        response.raise_for_status()
        payload = response.json()
        if "error" in payload:
            raise McpClientError(str(payload["error"]))
        return dict(payload.get("result") or {})

    async def _request_stdio(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.server.command:
            raise McpClientError("Local MCP server missing command.")
        process = await asyncio.create_subprocess_exec(
            self.server.command,
            *self.server.args,
            stdout=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            request = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": method,
                "params": params,
            }
            payload = json.dumps(request, ensure_ascii=False).encode("utf-8")
            framed = b"Content-Length: " + str(len(payload)).encode("ascii") + b"\r\n\r\n" + payload
            assert process.stdin is not None
            process.stdin.write(framed)
            await process.stdin.drain()
            result = await self._read_framed(process)
            return result
        finally:
            process.kill()
            await process.wait()

    async def _read_framed(self, process) -> dict[str, Any]:
        assert process.stdout is not None
        headers = b""
        while b"\r\n\r\n" not in headers:
            chunk = await process.stdout.read(1)
            if not chunk:
                raise McpClientError("No response from MCP stdio server.")
            headers += chunk
        header_blob, _, _rest = headers.partition(b"\r\n\r\n")
        content_length = 0
        for line in header_blob.decode("utf-8", errors="ignore").split("\r\n"):
            if line.lower().startswith("content-length:"):
                content_length = int(line.split(":", 1)[1].strip())
                break
        if content_length <= 0:
            raise McpClientError("Invalid MCP response framing.")
        body = await process.stdout.readexactly(content_length)
        payload = json.loads(body.decode("utf-8"))
        if "error" in payload:
            raise McpClientError(str(payload["error"]))
        return dict(payload.get("result") or {})
