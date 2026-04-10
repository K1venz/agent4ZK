from __future__ import annotations

import fnmatch
import json

from dodo.core.types import McpServerRecord, McpServerTransport
from dodo.settings import Settings


class McpTrustPolicy:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.local_allowlist = self._load_allowlist(settings.mcp_local_allowlist_json)

    def is_local_allowlisted(self, server: McpServerRecord) -> bool:
        if server.transport != McpServerTransport.LOCAL:
            return False
        if not self.local_allowlist:
            return False
        candidates = [
            server.name,
            server.command or "",
            " ".join(server.args),
        ]
        for pattern in self.local_allowlist:
            for candidate in candidates:
                if candidate and fnmatch.fnmatch(candidate, pattern):
                    return True
        return False

    def _load_allowlist(self, raw: str | None) -> list[str]:
        if not raw:
            return []
        payload = json.loads(raw)
        if not isinstance(payload, list):
            raise ValueError("DODO_MCP_LOCAL_ALLOWLIST_JSON must decode to a JSON array")
        return [str(item) for item in payload if str(item).strip()]
