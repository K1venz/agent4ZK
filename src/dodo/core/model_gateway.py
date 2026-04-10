from __future__ import annotations

import json
from collections import deque
from typing import Any, Protocol

from openai import APIStatusError, AsyncOpenAI

from dodo.core.types import ConversationMessage, LoopState, ModelTurn, ToolSpec, TokenUsage


class ModelGateway(Protocol):
    async def generate(
        self,
        *,
        prompt: str,
        conversation: list[ConversationMessage],
        tool_specs: list[ToolSpec],
        state: LoopState,
    ) -> ModelTurn: ...


class SequenceModelGateway:
    def __init__(self, turns: list[ModelTurn]) -> None:
        self._turns = deque(turns)

    async def generate(
        self,
        *,
        prompt: str,
        conversation: list[ConversationMessage],
        tool_specs: list[ToolSpec],
        state: LoopState,
    ) -> ModelTurn:
        if not self._turns:
            return ModelTurn(
                action_type="final_answer",
                message="No scripted turn available.",
            )
        return self._turns.popleft()


class OpenAICompatibleModelGateway:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_name: str,
        timeout_seconds: float = 60.0,
        provider: str = "auto",
        instruction_role: str = "auto",
        response_format_mode: str = "auto",
        extra_body_json: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model_name
        self.provider = provider.lower()
        self.instruction_role = instruction_role.lower()
        self.response_format_mode = response_format_mode.lower()
        self.extra_body = self._parse_extra_body(extra_body_json)
        self.client = AsyncOpenAI(
            api_key=api_key,
            base_url=self.base_url,
            timeout=timeout_seconds,
        )

    async def generate(
        self,
        *,
        prompt: str,
        conversation: list[ConversationMessage],
        tool_specs: list[ToolSpec],
        state: LoopState,
    ) -> ModelTurn:
        if self.model_name == "dodo-stub":
            return ModelTurn(
                action_type="final_answer",
                message="Stub model finished without remote inference.",
                token_usage=TokenUsage(input_tokens=len(prompt) // 4, output_tokens=12),
            )

        request_kwargs = self._build_request_kwargs(prompt=prompt, conversation=conversation)
        try:
            response = await self.client.chat.completions.create(**request_kwargs)
        except APIStatusError as exc:
            if not self._should_retry_without_response_format(exc, request_kwargs):
                raise
            request_kwargs.pop("response_format", None)
            response = await self.client.chat.completions.create(**request_kwargs)

        message_content = response.choices[0].message.content or "{}"
        parsed = _normalize_model_payload(_parse_model_payload(message_content), message_content)
        usage = response.usage
        return ModelTurn.model_validate(
            {
                **parsed,
                "token_usage": {
                    "input_tokens": usage.prompt_tokens if usage is not None else 0,
                    "output_tokens": usage.completion_tokens if usage is not None else 0,
                    "cached_tokens": (
                        getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0)
                        if usage is not None
                        else 0
                    ),
                },
                "raw_response": response.model_dump(mode="json"),
            }
        )

    def _instruction_role(self) -> str:
        if self.instruction_role != "auto":
            return self.instruction_role
        if self._resolved_provider() == "openai":
            return "developer"
        return "system"

    def _resolved_provider(self) -> str:
        if self.provider != "auto":
            return self.provider
        lowered = self.base_url.lower()
        if "api.openai.com" in lowered:
            return "openai"
        if "bigmodel.cn" in lowered or "zhipu" in lowered:
            return "zhipu"
        return "compatible"

    def _response_format(self) -> dict[str, str] | None:
        if self.response_format_mode == "none":
            return None
        if self.response_format_mode in {"auto", "json_object"}:
            return {"type": "json_object"}
        raise ValueError(f"unsupported response format mode: {self.response_format_mode}")

    def _build_request_kwargs(
        self,
        *,
        prompt: str,
        conversation: list[ConversationMessage],
    ) -> dict[str, Any]:
        request_kwargs: dict[str, Any] = {
            "model": self.model_name,
            "messages": [
                {"role": self._instruction_role(), "content": prompt},
                *[
                    {
                        "role": item.role if item.role in {"user", "assistant"} else "assistant",
                        "content": item.content,
                    }
                    for item in conversation[-12:]
                ],
            ],
        }
        response_format = self._response_format()
        if response_format is not None:
            request_kwargs["response_format"] = response_format
        if self.extra_body:
            request_kwargs["extra_body"] = self.extra_body
        return request_kwargs

    def _should_retry_without_response_format(
        self,
        exc: APIStatusError,
        request_kwargs: dict[str, Any],
    ) -> bool:
        if "response_format" not in request_kwargs:
            return False
        if self.response_format_mode != "auto":
            return False
        if exc.status_code not in {400, 404, 422}:
            return False
        message = str(exc).lower()
        markers = (
            "response_format",
            "json_object",
            "not supported",
            "unsupported",
            "invalid parameter",
        )
        return any(marker in message for marker in markers)

    def _parse_extra_body(self, extra_body_json: str | None) -> dict[str, Any]:
        if not extra_body_json:
            return {}
        parsed = json.loads(extra_body_json)
        if not isinstance(parsed, dict):
            raise ValueError("model extra body must decode to a JSON object")
        return parsed


def _parse_json_object(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.startswith("```")]
        text = "\n".join(lines).strip()
    return json.loads(text)


def _parse_model_payload(content: str) -> dict[str, Any]:
    text = content.strip()
    if not text:
        return {"action_type": "final_answer", "message": ""}
    try:
        return _parse_json_object(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            snippet = text[start : end + 1]
            try:
                return _parse_json_object(snippet)
            except json.JSONDecodeError:
                pass
        return {"action_type": "final_answer", "message": text}


def _normalize_model_payload(payload: dict[str, Any], raw_content: str) -> dict[str, Any]:
    normalized = dict(payload)
    action_type = normalized.get("action_type")
    if action_type not in {"final_answer", "tool_use", "request_clarification", "abort"}:
        action_type = "tool_use" if normalized.get("tool_calls") else "final_answer"
        normalized["action_type"] = action_type

    message = normalized.get("message")
    if not isinstance(message, str) or not message.strip():
        message = _coerce_message_alias(normalized)
    if (not isinstance(message, str) or not message.strip()) and action_type == "final_answer":
        message = raw_content.strip()
    if isinstance(message, str):
        normalized["message"] = message.strip()

    thinking_blocks = _coerce_thinking_blocks(normalized)
    if thinking_blocks:
        normalized["thinking_blocks"] = thinking_blocks

    return normalized


def _coerce_message_alias(payload: dict[str, Any]) -> str | None:
    for key in ("message", "content", "answer", "output", "final_output", "response", "text"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _coerce_thinking_blocks(payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("thinking_blocks", "thinking", "reasoning_blocks"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []
