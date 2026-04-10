from __future__ import annotations

from dodo.tools.base import Tool


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.spec.name] = tool

    def get(self, name: str) -> Tool:
        if name not in self._tools:
            raise KeyError(f"unknown tool: {name}")
        return self._tools[name]

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def list(self) -> list[Tool]:
        return sorted(self._tools.values(), key=lambda item: item.spec.name)

    def list_specs(self) -> list:
        return [tool.spec for tool in self.list()]

    def list_base_specs(self) -> list:
        return [tool.spec for tool in self.list() if tool.spec.catalog_group == "base"]

    def search(self, query: str, *, limit: int = 8) -> list[Tool]:
        needle = query.strip().lower()
        if not needle:
            return self.list()[:limit]
        tokens = [token for token in needle.replace("-", " ").replace("_", " ").split() if token]

        ranked: list[tuple[int, Tool]] = []
        for tool in self.list():
            haystack = " ".join(
                [
                    tool.spec.name,
                    tool.spec.compact_description,
                    tool.spec.description,
                    tool.spec.resource_scope,
                ]
            ).lower()
            score = 0
            if needle in tool.spec.name.lower():
                score += 8
            if needle in tool.spec.compact_description.lower():
                score += 5
            if needle in tool.spec.description.lower():
                score += 3
            if needle in tool.spec.resource_scope.lower():
                score += 1
            for token in tokens:
                if token in haystack:
                    score += 2
            if score <= 0:
                continue
            ranked.append((score, tool))
        ranked.sort(key=lambda item: (-item[0], item[1].spec.name))
        return [tool for _, tool in ranked[:limit]]
