from __future__ import annotations

from dodo.core.prompts import build_prompt_segments, infer_preferred_response_language
from dodo.core.types import ConversationMessage, ToolSpec


def test_infer_preferred_response_language_from_latest_user_message() -> None:
    conversation = [
        ConversationMessage(role="user", content="hello"),
        ConversationMessage(role="assistant", content="hi"),
        ConversationMessage(role="user", content="你可以帮我打开文件吗"),
    ]

    assert infer_preferred_response_language(conversation) == "zh-CN"


def test_infer_preferred_response_language_prefers_metadata_override() -> None:
    conversation = [
        ConversationMessage(
            role="user",
            content="hello",
            metadata={"preferred_response_language": "en-US"},
        ),
        ConversationMessage(
            role="user",
            content="你好",
            metadata={"preferred_response_language": "zh-CN"},
        ),
    ]

    assert infer_preferred_response_language(conversation) == "zh-CN"


def test_build_prompt_segments_includes_preferred_response_language() -> None:
    segments = build_prompt_segments(
        tool_specs=[],
        detailed_tool_specs=[],
        current_time="2026-04-10T12:00:00Z",
        workspace_state="/tmp/workspace",
        memory_pointers=[],
        conversation=[ConversationMessage(role="user", content="你好，帮我看看这个文件")],
        recent_observations=[],
        conversation_window=8,
        recent_observation_limit=5,
        tool_prompt_compact_threshold=18,
    )

    dynamic_suffix = next(segment for segment in segments if segment.name == "dynamic_suffix")
    assert "preferred_response_language: zh-CN" in dynamic_suffix.content


def test_build_prompt_segments_compacts_large_base_tool_catalog() -> None:
    tool_specs = [
        ToolSpec(
            name=f"tool_{index}",
            description=f"Long description for tool {index}.",
            compact_description=f"Compact tool {index}.",
        )
        for index in range(20)
    ]

    segments = build_prompt_segments(
        tool_specs=tool_specs,
        detailed_tool_specs=[],
        current_time="2026-04-10T12:00:00Z",
        workspace_state="/tmp/workspace",
        memory_pointers=[],
        conversation=[ConversationMessage(role="user", content="hello")],
        recent_observations=[],
        conversation_window=8,
        recent_observation_limit=5,
        tool_prompt_compact_threshold=18,
    )

    tool_segment = next(segment for segment in segments if segment.name == "tool_contract_pack")
    assert "compact catalog" in tool_segment.content.lower()
    assert "tool_search" in tool_segment.content


def test_build_prompt_segments_splits_dynamic_tools_out_of_stable_catalog() -> None:
    segments = build_prompt_segments(
        tool_specs=[
            ToolSpec(
                name="read_file",
                description="Read a file.",
                compact_description="Read a file.",
                catalog_group="base",
            ),
            ToolSpec(
                name="remote_tool",
                description="Call a remote MCP action.",
                compact_description="Remote MCP action.",
                catalog_group="dynamic",
            ),
        ],
        detailed_tool_specs=[],
        current_time="2026-04-10T12:00:00Z",
        workspace_state="/tmp/workspace",
        memory_pointers=[],
        conversation=[ConversationMessage(role="user", content="hello")],
        recent_observations=[],
        conversation_window=8,
        recent_observation_limit=5,
        tool_prompt_compact_threshold=18,
    )

    stable_tool_segment = next(segment for segment in segments if segment.name == "tool_contract_pack")
    dynamic_tool_segment = next(segment for segment in segments if segment.name == "dynamic_tool_catalog")
    assert "read_file" in stable_tool_segment.content
    assert "remote_tool" not in stable_tool_segment.content
    assert dynamic_tool_segment.stable is False
    assert "remote_tool" in dynamic_tool_segment.content


def test_build_prompt_segments_uses_compact_catalog_even_for_small_tool_sets() -> None:
    segments = build_prompt_segments(
        tool_specs=[
            ToolSpec(
                name="read_file",
                description="Read a text file from the workspace.",
                compact_description="Read a workspace file.",
            ),
        ],
        detailed_tool_specs=[],
        current_time="2026-04-10T12:00:00Z",
        workspace_state="/tmp/workspace",
        memory_pointers=[],
        conversation=[ConversationMessage(role="user", content="hello")],
        recent_observations=[],
        conversation_window=8,
        recent_observation_limit=5,
        tool_prompt_compact_threshold=18,
    )

    tool_segment = next(segment for segment in segments if segment.name == "tool_contract_pack")
    assert "compact catalog" in tool_segment.content.lower()
    assert "read_file: Read a workspace file." in tool_segment.content
    assert "Read a text file from the workspace." not in tool_segment.content
    assert "read-only" not in tool_segment.content
    assert "approval" not in tool_segment.content


def test_build_prompt_segments_only_injects_detailed_tool_contracts_for_requested_tools() -> None:
    segments = build_prompt_segments(
        tool_specs=[
            ToolSpec(
                name="read_file",
                description="Read a text file from the workspace.",
                compact_description="Read a workspace file.",
            ),
            ToolSpec(
                name="write_file",
                description="Write a file inside the workspace.",
                compact_description="Create or overwrite a workspace file.",
            ),
        ],
        detailed_tool_specs=[
            ToolSpec(
                name="read_file",
                description="Read a text file from the workspace.",
                compact_description="Read a workspace file.",
            ),
        ],
        current_time="2026-04-10T12:00:00Z",
        workspace_state="/tmp/workspace",
        memory_pointers=[],
        conversation=[ConversationMessage(role="user", content="hello")],
        recent_observations=[],
        conversation_window=8,
        recent_observation_limit=5,
        tool_prompt_compact_threshold=18,
    )

    detailed_segment = next(segment for segment in segments if segment.name == "detailed_tool_contracts")
    assert detailed_segment.stable is False
    assert "Detailed tool contracts for this assistant trajectory:" in detailed_segment.content
    assert "read_file: Read a text file from the workspace." in detailed_segment.content
    assert "write_file: Write a file inside the workspace." not in detailed_segment.content
