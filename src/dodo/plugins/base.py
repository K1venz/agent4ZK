from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from dodo.core.types import PluginSource


class PluginManifest(BaseModel):
    name: str
    version: str = "0.1.0"
    entrypoint: str | None = None
    permissions: list[str] = Field(default_factory=list)
    tools: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    source: PluginSource = PluginSource.LOCAL
