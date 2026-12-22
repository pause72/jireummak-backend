"""실제 LangChain·OpenAI SDK를 모의 HTTP 전송에 연결해 Luna 계약을 검증한다."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from app.coaching.agents import graph, runtime
from app.coaching.contracts import Advice
from app.core.config import ProviderPrice, Settings


def payload():
    return {
        "summary": "구매 이유를 살펴봐요.",
        "questions": ["자주 사용할까요?"],
        "buyReasons": [],
        "resistReasons": [],
        "action": "대안을 비교해요.",
    }


def completion(*, content=None, finish_reason="stop", refusal=None):
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-offline-test",
            "object": "chat.completion",
            "created": 0,
            "model": "gpt-6-luna",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish_reason,
                    "message": {
                        "role": "assistant",
                        "refusal": refusal,
                        "content": json.dumps(payload(), ensure_ascii=False)
                        if content is None
                        else content,
                    },
                }
            ],
            "usage": {"prompt_tokens": 2000, "completion_tokens": 700, "total_tokens": 2700},
        },
    )


@pytest.fixture
def luna_client(monkeypatch):
    settings = Settings(
        _env_file=None,
        openai_model="gpt-6-luna",
        openai_api_key="fake-key",
        jev_api_key="",
        anthropic_api_key="",
        anthropic_model="mock-claude",
        ai_provider_prices={
            "openai:gpt-6-luna": ProviderPrice(input_per_million=0.10, output_per_million=0.50)
        },
    )
    monkeypatch.setattr(graph, "get_settings", lambda: settings)
    monkeypatch.setattr(runtime, "get_settings", lambda: settings)
    monkeypatch.setattr(runtime, "breaker", runtime.CircuitBreaker())
    requests = []
    fallbacks = []

    async def claude(*args):
        fallbacks.append(True)
        return Advice.model_validate(payload()), "mock-claude", 10, 5

    monkeypatch.setattr(graph, "claude_advice", claude)

    def run(reply, *, advice_type="coaching"):
        def transport(request):
            requests.append(json.loads(request.content))
            assert request.url == "https://api.openai.com/v1/chat/completions"
            assert request.headers["authorization"] == "Bearer fake-key"
            return reply(request)

        async def scenario():
            # 두 SDK 클라이언트를 모두 모의 전송에 연결해 실제 키·네트워크를 사용하지 않는다.
            with httpx.Client(transport=httpx.MockTransport(transport), trust_env=False) as client:
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(transport), trust_env=False
                ) as async_client:

                    def create_model(**kwargs):
                        return ChatOpenAI(
                            **kwargs,
                            base_url="https://api.openai.com/v1",
                            http_client=client,
                            http_async_client=async_client,
                        )

                    monkeypatch.setattr(graph, "ChatOpenAI", create_model)
                    return await graph.generate(
                        {
                            "adviceType": advice_type,
                            "userMessage": "지금 구매해야 할까요?",
                            "name": "테스트 헤드폰",
                            "price": 100000,
                        }
                    )

        return asyncio.run(scenario())

    return settings, requests, fallbacks, run


@pytest.mark.parametrize(
    "advice_type", ["coaching", "reflection", "insight", "question_recommendation"]
)
def test_luna_sdk_request_schema_and_cost(luna_client, advice_type):
    _, requests, fallbacks, run = luna_client
    result = run(lambda request: completion(), advice_type=advice_type)
    assert result.provider == "openai"
    assert result.model == "gpt-6-luna"
    assert result.advice == Advice.model_validate(payload())
    assert result.token_input == 2000 and result.token_output == 700
    assert not fallbacks and len(requests) == 1
    request = requests[0]
    assert request["model"] == "gpt-6-luna"
    assert request["reasoning_effort"] == "none"
    assert request["max_completion_tokens"] == 700
    assert request["store"] is False
    assert "temperature" not in request and "top_p" not in request
    assert "tools" not in request and "max_tokens" not in request
    response_format = request["response_format"]
    assert response_format["type"] == "json_schema"
    schema = response_format["json_schema"]
    assert schema["strict"] is True
    assert schema["schema"]["additionalProperties"] is False
    assert set(schema["schema"]["required"]) == set(payload())
    assert schema["schema"]["properties"]["summary"]["maxLength"] == 500
    assert schema["schema"]["properties"]["questions"]["maxItems"] == 5
    assert schema["schema"]["properties"]["questions"]["items"]["maxLength"] == 200
    assert any(graph.TASKS[advice_type] in message["content"] for message in request["messages"])
    assert result.provider_calls[0]["estimatedCostUsd"] == pytest.approx(0.00055)


@pytest.mark.parametrize("status", [401, 404, 429, 500])
def test_luna_http_failure_falls_back_without_extra_attempts(luna_client, status):
    _, requests, fallbacks, run = luna_client
    result = run(lambda request: httpx.Response(status, json={"error": {"message": "mock error"}}))
    assert result.provider == "claude"
    assert "openai_unavailable" in result.reasons
    assert len(requests) == 1 and len(fallbacks) == 1
    assert result.provider_calls[0]["outcome"] == "failed"


@pytest.mark.parametrize("case", ["refusal", "truncated", "invalid_schema", "unsafe_output"])
def test_luna_unusable_output_falls_back(luna_client, case):
    _, requests, fallbacks, run = luna_client

    def reply(request):
        if case == "refusal":
            return completion(content="", refusal="I cannot help with this request.")
        if case == "truncated":
            return completion(content='{"summary":', finish_reason="length")
        if case == "invalid_schema":
            return completion(content=json.dumps({"summary": "missing required fields"}))
        return completion(content=json.dumps({**payload(), "summary": "당장 결제하세요"}))

    result = run(reply)
    assert result.provider == "claude"
    assert len(requests) == 1 and len(fallbacks) == 1
    if case == "unsafe_output":
        assert "output_guardrail_failed" in result.reasons
        assert result.provider_calls[0]["tokenInput"] == 2000


def test_luna_sdk_timeout_uses_existing_fallback_policy(luna_client):
    _, requests, fallbacks, run = luna_client

    def timeout(request):
        raise httpx.ReadTimeout("simulated timeout", request=request)

    result = run(timeout)
    assert result.provider == "claude"
    assert "openai_timeout" in result.reasons
    assert len(requests) == 1 and len(fallbacks) == 1


def test_legacy_non_reasoning_model_does_not_receive_luna_parameter(luna_client):
    settings, requests, _, run = luna_client
    settings.openai_model = "gpt-4.1-mini"
    assert run(lambda request: completion()).provider == "openai"
    assert requests[0]["model"] == "gpt-4.1-mini"
    assert "reasoning_effort" not in requests[0]


def test_missing_openai_key_skips_http_and_uses_fallback(luna_client):
    settings, requests, fallbacks, run = luna_client
    settings.openai_api_key = SecretStr("")
    assert run(lambda request: completion()).provider == "claude"
    assert not requests and len(fallbacks) == 1


def test_luna_defaults_and_env_example_agree(monkeypatch):
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    settings = Settings(_env_file=None)
    assert settings.openai_model == "gpt-6-luna"
    text = (Path(__file__).parents[1] / ".env.example").read_text(encoding="utf-8")
    keys = [
        line.split("=", 1)[0] for line in text.splitlines() if line and not line.startswith("#")
    ]
    assert len(keys) == len(set(keys))
    assert "OPENAI_MODEL=gpt-6-luna" in text
