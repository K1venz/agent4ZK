from __future__ import annotations

import json
from pathlib import Path

from dodo.settings import Settings


class PluginDiscovery:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def manifest_paths(self) -> list[Path]:
        manifests: list[Path] = []
        for root in self._roots():
            if not root.exists():
                continue
            manifests.extend(sorted(root.glob("*/plugin.json")))
            manifests.extend(sorted(root.glob("*/.codex-plugin/plugin.json")))
        seen: set[str] = set()
        unique: list[Path] = []
        for path in manifests:
            resolved = str(path.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            unique.append(path.resolve())
        return unique

    def _roots(self) -> list[Path]:
        if self.settings.plugin_discovery_roots_json:
            payload = json.loads(self.settings.plugin_discovery_roots_json)
            if not isinstance(payload, list):
                raise ValueError("DODO_PLUGIN_DISCOVERY_ROOTS_JSON must decode to a JSON array")
            return [Path(item).expanduser().resolve() for item in payload]
        workspace_root = self.settings.workspace_root.resolve()
        return [
            workspace_root / ".dodo" / "plugins",
            workspace_root / "plugins",
        ]
