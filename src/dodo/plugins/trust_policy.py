from __future__ import annotations

import fnmatch
import json

from dodo.core.types import PluginRecord, PluginSource
from dodo.settings import Settings


class PluginTrustPolicy:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.local_allowlist = self._load_list(settings.plugin_local_allowlist_json)

    def is_local_allowlisted(self, plugin: PluginRecord) -> bool:
        if plugin.source != PluginSource.LOCAL:
            return False
        if not self.local_allowlist:
            return False
        candidates = [
            plugin.name,
            plugin.manifest_path or "",
            plugin.entrypoint or "",
        ]
        for pattern in self.local_allowlist:
            for candidate in candidates:
                if candidate and fnmatch.fnmatch(candidate, pattern):
                    return True
        return False

    def _load_list(self, raw: str | None) -> list[str]:
        if not raw:
            return []
        payload = json.loads(raw)
        if not isinstance(payload, list):
            raise ValueError("DODO_PLUGIN_LOCAL_ALLOWLIST_JSON must decode to a JSON array")
        return [str(item) for item in payload if str(item).strip()]
