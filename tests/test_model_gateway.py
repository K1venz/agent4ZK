from __future__ import annotations

from dodo.core.model_gateway import OpenAICompatibleModelGateway, _normalize_model_payload, _parse_model_payload
from dodo.core.types import ConversationMessage


def test_openai_gateway_uses_developer_role() -> None:
    gateway = OpenAICompatibleModelGateway(
        base_url="https://api.openai.com/v1",
        api_key="test",
        model_name="gpt-4.1-mini",
    )

    payload = gateway._build_request_kwargs(  # type: ignore[attr-defined]
        prompt="You are a test assistant.",
        conversation=[ConversationMessage(role="user", content="hello")],
    )

    assert payload["messages"][0]["role"] == "developer"
    assert payload["response_format"] == {"type": "json_object"}


def test_zhipu_gateway_uses_system_role() -> None:
    gateway = OpenAICompatibleModelGateway(
        base_url="https://open.bigmodel.cn/api/paas/v4/",
        api_key="test",
        model_name="glm-4-plus",
        provider="zhipu",
    )

    payload = gateway._build_request_kwargs(  # type: ignore[attr-defined]
        prompt="You are a test assistant.",
        conversation=[ConversationMessage(role="user", content="hello")],
    )

    assert payload["messages"][0]["role"] == "system"
    assert payload["response_format"] == {"type": "json_object"}


def test_gateway_supports_disabling_response_format_and_extra_body() -> None:
    gateway = OpenAICompatibleModelGateway(
        base_url="http://localhost:11434/v1",
        api_key="test",
        model_name="llama3",
        response_format_mode="none",
        extra_body_json='{"temperature":0.2}',
    )

    payload = gateway._build_request_kwargs(  # type: ignore[attr-defined]
        prompt="You are a test assistant.",
        conversation=[ConversationMessage(role="user", content="hello")],
    )

    assert "response_format" not in payload
    assert payload["extra_body"] == {"temperature": 0.2}


def test_model_gateway_normalizes_final_answer_aliases() -> None:
    payload = _normalize_model_payload(
        {
            "action_type": "final_answer",
            "content": "Hello from alias field.",
        },
        '{"action_type":"final_answer","content":"Hello from alias field."}',
    )
    assert payload["action_type"] == "final_answer"
    assert payload["message"] == "Hello from alias field."


def test_model_gateway_falls_back_to_raw_text_when_not_json() -> None:
    payload = _normalize_model_payload(
        _parse_model_payload("Plain text answer."),
        "Plain text answer.",
    )
    assert payload["action_type"] == "final_answer"
    assert payload["message"] == "Plain text answer."


def test_model_gateway_preserves_thinking_blocks() -> None:
    payload = _normalize_model_payload(
        {
            "action_type": "final_answer",
            "message": "done",
            "thinking_blocks": [{"type": "thinking", "text": "hidden"}],
        },
        '{"action_type":"final_answer","message":"done"}',
    )

    assert payload["thinking_blocks"] == [{"type": "thinking", "text": "hidden"}]
