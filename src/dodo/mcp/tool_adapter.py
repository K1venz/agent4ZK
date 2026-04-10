from __future__ import annotations

import json

from dodo.core.types import ContextModifier, McpToolRecord, ToolObservation, ToolSpec
from dodo.tools.base import ToolExecutionContext, build_tool


class McpToolAdapter:
    def __init__(self, invoker) -> None:
        self.invoker = invoker

    def to_tool_spec(self, tool: McpToolRecord) -> ToolSpec:
        return ToolSpec(
            name=tool.name,
            description=tool.description,
            compact_description=tool.description.strip()[:120],
            input_schema=tool.input_schema,
            is_read_only=False,
            is_concurrency_safe=False,
            requires_approval=tool.requires_approval,
            catalog_group="dynamic",
        )

    def to_tool(self, tool: McpToolRecord):
        async def _handler(arguments: dict, context: ToolExecutionContext) -> ToolObservation:
            payload = await self.invoker(tool.server_id, tool.metadata.get("mcp_name", tool.name), arguments)
            content = json_content(payload)
            return ToolObservation(
                call_id=arguments.get("_call_id", f"mcp_{tool.tool_id}"),
                tool_name=tool.name,
                success=bool(payload.get("success", True)),
                content=content,
                data=payload,
                context_modifier=ContextModifier(summary=f"Executed MCP tool {tool.name}"),
            )

        return build_tool(
            name=tool.name,
            description=tool.description,
            handler=_handler,
            input_schema=tool.input_schema,
            is_read_only=False,
            is_concurrency_safe=False,
            side_effect_level="medium",
            resource_scope=f"mcp:{tool.server_id}",
            requires_approval=tool.requires_approval,
            max_result_chars=20_000,
            catalog_group="dynamic",
            classifier_input_builder=lambda arguments: json.dumps(arguments, ensure_ascii=False, sort_keys=True),
        )


def json_content(payload: dict) -> str:
    if "content" in payload:
        value = payload["content"]
        if isinstance(value, str):
            return value
        return json.dumps(value, ensure_ascii=False, indent=2)
    return json.dumps(payload, ensure_ascii=False, indent=2)
