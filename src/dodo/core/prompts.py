from __future__ import annotations

from hashlib import sha256
from typing import Iterable
import re

from dodo.core.types import ConversationMessage, MemoryPointer, PromptSegment, ToolObservation, ToolSpec


CORE_POLICY_PACK = """You are Dodo, a disciplined single-agent execution kernel.

Rules:
- Think in a ReAct loop: observe, decide, act, observe.
- Emit only valid JSON with one action_type from:
  final_answer, tool_use, request_clarification, abort
- If using tools, provide tool_calls as an array.
- Do not claim tools ran unless observations are present.
- Prefer agentic search before guessing.
- Respect safety policy and workspace boundaries.
- Reply in the same language as the user's latest message unless the user explicitly asks for another language.
- Do not switch to English by default when the user is writing in Chinese.
- The default tool list is a compact catalog, not full contracts.
- After you explicitly select tools in a tool_use turn, the next query may inject full contracts for those selected tools only.
- If a tool's contract is unclear before selection, call tool_search first.
"""

DOMAIN_ROLE_PACK = """Execution contract:
- Prefer read-only discovery before proposing write actions.
- Group concurrent-safe read tools together when multiple reads are needed.
- If a planned write depends on stale context, re-plan instead of forcing the write.
- Treat truncated, snipped, or microcompacted observations as partial evidence.
- Use memory pointers as hints, not as proof when fresher tool results exist.
"""

DYNAMIC_BOUNDARY = "\n### DODO_DYNAMIC_CONTEXT ###\n"

HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def stable_hash(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def render_tool_contract(tool_specs: Iterable[ToolSpec]) -> str:
    lines = ["Available tools:"]
    for spec in sorted(tool_specs, key=lambda item: item.name):
        lines.append(
            (
                f"- {spec.name}: {spec.description} "
                f"(read_only={spec.is_read_only}, "
                f"concurrency_safe={spec.is_concurrency_safe}, "
                f"scope={spec.resource_scope}, "
                f"approval_required={spec.requires_approval}, "
                f"destructive={spec.is_destructive})"
            )
        )
    return "\n".join(lines)


def render_tool_catalog(tool_specs: Iterable[ToolSpec]) -> str:
    lines = [
        "Available tools (compact catalog):",
        "- Each entry contains only the tool name and a one-line summary.",
        "- Do not infer argument details from this compact catalog.",
        "- If a tool's contract is unclear, call tool_search before using it.",
    ]
    for spec in sorted(tool_specs, key=lambda item: item.name):
        summary = spec.compact_description or spec.description
        lines.append(f"- {spec.name}: {summary}")
    return "\n".join(lines)


def render_detailed_tool_contracts(tool_specs: Iterable[ToolSpec]) -> str:
    detailed_specs = sorted(tool_specs, key=lambda item: item.name)
    if not detailed_specs:
        return ""
    return "\n".join(
        [
            "Detailed tool contracts for this assistant trajectory:",
            "- These full contracts were injected because the model either selected these tools earlier or discovered them via tool_search.",
            "- Prefer these detailed contracts over guessing argument shapes from the compact catalog.",
            render_tool_contract(detailed_specs),
        ]
    )


def render_dynamic_suffix(
    *,
    current_time: str,
    workspace_state: str,
    memory_pointers: list[MemoryPointer],
    conversation: list[ConversationMessage],
    recent_observations: list[ToolObservation],
    conversation_window: int,
    recent_observation_limit: int,
) -> str:
    preferred_response_language = infer_preferred_response_language(conversation)
    pointer_lines = [
        f"- {pointer.title} [{pointer.source}] {pointer.excerpt}"
        for pointer in memory_pointers
    ]
    conversation_lines = [
        f"{item.role}: {item.content}" for item in conversation[-conversation_window:]
    ]
    observation_lines = [
        f"- {item.tool_name}: {item.content[:400]}"
        for item in recent_observations[-recent_observation_limit:]
    ]
    sections = [
        f"current_time: {current_time}",
        f"workspace_state: {workspace_state}",
        f"preferred_response_language: {preferred_response_language}",
        "memory_pointers:",
        "\n".join(pointer_lines) if pointer_lines else "- none",
        "recent_conversation:",
        "\n".join(conversation_lines) if conversation_lines else "- none",
        "recent_tool_observations:",
        "\n".join(observation_lines) if observation_lines else "- none",
    ]
    return "\n".join(sections)


def infer_preferred_response_language(conversation: list[ConversationMessage]) -> str:
    for item in reversed(conversation):
        if item.role != "user":
            continue
        metadata = item.metadata or {}
        for key in ("preferred_response_language", "language", "locale"):
            value = metadata.get(key)
            if isinstance(value, str) and value.strip():
                normalized = value.strip()
                if normalized.lower().startswith("zh"):
                    return "zh-CN"
                if normalized.lower().startswith("en"):
                    return "en-US"
        content = item.content.strip()
        if not content:
            continue
        if HAN_RE.search(content):
            return "zh-CN"
        return "en-US"
    return "en-US"


def validate_static_prompt(static_content: str) -> None:
    banned_fragments = [
        "current_time:",
        "workspace_state:",
        "session_id",
        "run_id",
        "created_at",
    ]
    for fragment in banned_fragments:
        if fragment in static_content:
            raise ValueError(f"dynamic content leaked into static prompt: {fragment}")


def build_prompt_segments(
    *,
    tool_specs: list[ToolSpec],
    detailed_tool_specs: list[ToolSpec],
    current_time: str,
    workspace_state: str,
    memory_pointers: list[MemoryPointer],
    conversation: list[ConversationMessage],
    recent_observations: list[ToolObservation],
    conversation_window: int,
    recent_observation_limit: int,
    tool_prompt_compact_threshold: int,
) -> list[PromptSegment]:
    core_policy = CORE_POLICY_PACK.strip()
    base_tool_specs = [spec for spec in tool_specs if spec.catalog_group == "base"]
    dynamic_tool_specs = [spec for spec in tool_specs if spec.catalog_group != "base"]
    tool_contract = render_tool_catalog(base_tool_specs)
    dynamic_tool_catalog = ""
    if dynamic_tool_specs:
        dynamic_tool_catalog = (
            "Dynamic tools available this run:\n"
            + render_tool_catalog(dynamic_tool_specs)
        )
    detailed_tool_contracts = render_detailed_tool_contracts(detailed_tool_specs)
    domain_role = DOMAIN_ROLE_PACK.strip()
    for static_content in (core_policy, tool_contract, domain_role, DYNAMIC_BOUNDARY):
        validate_static_prompt(static_content)
    dynamic_content = render_dynamic_suffix(
        current_time=current_time,
        workspace_state=workspace_state,
        memory_pointers=memory_pointers,
        conversation=conversation,
        recent_observations=recent_observations,
        conversation_window=conversation_window,
        recent_observation_limit=recent_observation_limit,
    )
    return [
        PromptSegment(
            name="core_policy_pack",
            content=core_policy,
            stable=True,
            hash=stable_hash(core_policy),
        ),
        PromptSegment(
            name="tool_contract_pack",
            content=tool_contract,
            stable=True,
            hash=stable_hash(tool_contract),
        ),
        PromptSegment(
            name="dynamic_tool_catalog",
            content=dynamic_tool_catalog,
            stable=False,
            hash=stable_hash(dynamic_tool_catalog),
        ),
        PromptSegment(
            name="detailed_tool_contracts",
            content=detailed_tool_contracts,
            stable=False,
            hash=stable_hash(detailed_tool_contracts),
        ),
        PromptSegment(
            name="domain_role_pack",
            content=domain_role,
            stable=True,
            hash=stable_hash(domain_role),
        ),
        PromptSegment(
            name="dynamic_boundary",
            content=DYNAMIC_BOUNDARY,
            stable=True,
            hash=stable_hash(DYNAMIC_BOUNDARY),
        ),
        PromptSegment(
            name="dynamic_suffix",
            content=dynamic_content,
            stable=False,
            hash=stable_hash(dynamic_content),
        ),
    ]


def compile_prompt(segments: list[PromptSegment]) -> str:
    return "".join(segment.content for segment in segments)
