from __future__ import annotations

import json
from pathlib import Path

from dodo.core.types import PluginSource
from dodo.plugins.base import PluginManifest


class PluginLoader:
    def load_manifest(self, manifest_path: Path) -> PluginManifest:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"Invalid plugin manifest: {manifest_path}")
        payload.setdefault("source", PluginSource.LOCAL.value)
        return PluginManifest.model_validate(payload)
