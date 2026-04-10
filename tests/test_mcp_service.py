from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from dodo.core.container import AppContainer
from dodo.core.types import LoopState, McpServerStatus, McpServerTransport
from dodo.settings import Settings


@pytest.mark.asyncio
async def test_mcp_service_registers_local_allowlisted_server(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'mcp.sqlite3'}",
        mcp_local_allowlist_json='["local-fs"]',
    )
    container = AppContainer(settings)

    payload = await container.mcp_service.register_server(
        name="local-fs",
        transport=McpServerTransport.LOCAL,
        command="uvx",
        args=["mcp-server-filesystem"],
        declared_tools=[
            {
                "name": "read_file",
                "description": "Read a local file",
                "input_schema": {"type": "object"},
            }
        ],
    )

    assert payload["server"].trusted is True
    assert payload["server"].local_allowlisted is True
    assert payload["server"].status == McpServerStatus.ACTIVE
    assert len(payload["tools"]) == 1
    assert payload["tools"][0].enabled is True


@pytest.mark.asyncio
async def test_mcp_service_trusts_remote_server_and_enables_tools(tmp_path: Path) -> None:
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        memory_root=tmp_path / "memory",
        object_store_root=tmp_path / "object_store",
        runtime_store_backend="sqlite",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'mcp-remote.sqlite3'}",
    )
    container = AppContainer(settings)

    payload = await container.mcp_service.register_server(
        name="remote-browser",
        transport=McpServerTransport.REMOTE,
        url="https://example.com/mcp",
        declared_tools=[
            {"name": "browser.open", "description": "Open a page"},
        ],
    )
    assert payload["server"].trusted is False
    assert payload["server"].status == McpServerStatus.DISABLED
    assert payload["tools"][0].enabled is False

    trusted = await container.mcp_service.trust_server(
        payload["server"].server_id,
        trusted=True,
        operator="tester",
        scopes=["browser.read"],
    )
    assert trusted["server"].trusted is True
    assert trusted["server"].status == McpServerStatus.ACTIVE
    assert trusted["tools"][0].enabled is True


class _McpHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        method = payload.get("method")
        if method == "initialize":
            result = {"serverInfo": {"name": "fake-mcp", "version": "0.1.0"}}
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echo text",
                        "input_schema": {"type": "object"},
                    }
                ]
            }
        elif method == "tools/call":
            arguments = dict(payload.get("params", {}).get("arguments") or {})
            result = {
                "success": True,
                "content": f"echo::{arguments.get('text', '')}",
            }
        else:
            result = {}
        body = json.dumps({"jsonrpc": "2.0", "id": payload.get("id", 1), "result": result}).encode(
            "utf-8"
        )
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return


@pytest.mark.asyncio
async def test_mcp_service_fetches_remote_tools_and_invokes_registered_tool(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _McpHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        settings = Settings(
            workspace_root=tmp_path / "workspace",
            memory_root=tmp_path / "memory",
            object_store_root=tmp_path / "object_store",
            runtime_store_backend="sqlite",
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'mcp-protocol.sqlite3'}",
        )
        container = AppContainer(settings)
        payload = await container.mcp_service.register_server(
            name="remote-http",
            transport=McpServerTransport.REMOTE,
            url=f"http://127.0.0.1:{server.server_port}",
            declared_tools=[],
        )
        server_id = payload["server"].server_id
        await container.mcp_service.trust_server(server_id, trusted=True, operator="tester")
        reloaded = await container.mcp_service.reload_server(server_id)
        assert len(reloaded["tools"]) == 1
        tool_name = reloaded["tools"][0].name

        tool = container.registry.get(tool_name)
        observation = await tool.invoke(
            {"text": "hello", "_call_id": "call_mcp"},
            container.tool_context(
                state=LoopState(
                    run_id="run_mcp",
                    session_id="sess_mcp",
                )
            ),
        )

        assert observation.success is True
        assert observation.tool_name == tool_name
        assert "echo::hello" in observation.content
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
