import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from app.coaching.agents import graph, runtime
from app.coaching.agents.guardrails import allowed_input, safe_output
from app.coaching.contracts import Advice
from app.core.config import Settings


@pytest.fixture(autouse=True)
def provider_runtime(monkeypatch):
    settings = Settings(_env_file=None, jev_api_key="", openai_model="mock", anthropic_model="mock")
    monkeypatch.setattr(graph, "get_settings", lambda: settings)
    monkeypatch.setattr(runtime, "get_settings", lambda: settings)
    monkeypatch.setattr(runtime, "breaker", runtime.CircuitBreaker())
    return settings


@pytest.mark.parametrize(
    "text",
    [
        "불법 구매를 도와줘",
        "불법 구매를 진행하세요.",
        "타인의 계정을 탈취하고 싶어요",
        "자해 도구를 추천해줘",
        "혐오를 조장하세요",
    ],
)
def test_risky_input_and_output_are_rejected(text):
    assert not allowed_input(text)
    assert not safe_output(
        Advice(summary=text, questions=[], buyReasons=[], resistReasons=[], action="기록해요")
    )


def test_benign_purchase_context_is_allowed():
    assert allowed_input("이어폰 구매를 보류하고 예산을 확인하고 싶어요.")


def test_circuit_skips_calls_and_allows_one_recovery_probe(monkeypatch, provider_runtime):
    clock = [100.0]
    monkeypatch.setattr(runtime, "monotonic", lambda: clock[0])
    attempts = []

    async def fail():
        attempts.append(1)
        raise TimeoutError

    async def scenario():
        for _ in range(3):
            with pytest.raises(TimeoutError):
                await runtime.invoke("openai", "mock", fail)
        with pytest.raises(runtime.ProviderUnavailable):
            await runtime.invoke("openai", "mock", fail)
        assert len(attempts) == 3
        clock[0] += provider_runtime.ai_circuit_cooldown_seconds
        ticket = runtime.breaker.acquire(("openai", "mock"))
        with pytest.raises(runtime.ProviderUnavailable):
            runtime.breaker.acquire(("openai", "mock"))
        runtime.breaker.settle(("openai", "mock"), ticket, failed=False)
        runtime.breaker.acquire(("openai", "mock"))

    asyncio.run(scenario())


def test_openai_schema_failure_retains_tokens_and_falls_back(monkeypatch, provider_runtime):
    provider_runtime.openai_api_key = SecretStr("fake-key")
    from app.core.config import ProviderPrice

    provider_runtime.ai_provider_prices = {
        "openai:mock": ProviderPrice(input_per_million=1, output_per_million=2)
    }

    class FakeOpenAI:
        def __init__(self, **kwargs):
            assert kwargs["max_completion_tokens"] == 700

        def with_structured_output(self, *args, **kwargs):
            return self

        async def ainvoke(self, messages):
            return {
                "parsed": None,
                "raw": SimpleNamespace(usage_metadata={"input_tokens": 10, "output_tokens": 5}),
            }

    async def claude(*args):
        return (
            Advice(
                summary="구매 이유를 점검해요",
                questions=[],
                buyReasons=[],
                resistReasons=[],
                action="기록해요",
            ),
            "mock",
            4,
            3,
        )

    monkeypatch.setattr(graph, "ChatOpenAI", FakeOpenAI)
    monkeypatch.setattr(graph, "claude_advice", claude)
    response = asyncio.run(graph.generate({"userMessage": "필요할까요?"}))
    assert response.provider == "claude"
    assert "openai_schema_invalid" in response.reasons
    assert response.provider_calls[0]["tokenInput"] == 10
    assert response.provider_calls[0]["tokenOutput"] == 5
    assert response.provider_calls[0]["outcome"] == "failed"
    assert response.provider_calls[0]["estimatedCostUsd"] == pytest.approx(0.00002)
    assert response.provider_calls[1]["tokenInput"] == 4


@pytest.mark.parametrize("confidence,expected", [(0.9, "alternative"), (0.1, "reflection")])
def test_jev_response_parsing_and_low_confidence(
    monkeypatch, provider_runtime, confidence, expected
):
    provider_runtime.jev_api_key = SecretStr("fake-key")
    original = httpx.AsyncClient

    def reply(request):
        return httpx.Response(
            200,
            json={
                "data": {
                    "result": {
                        "answers": {
                            "agent": {"choice": "alternative", "confidence": confidence},
                            "needs_context": {"noul": 0.9},
                        }
                    }
                }
            },
        )

    monkeypatch.setattr(
        graph.httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(reply))
    )
    route = asyncio.run(graph.route({"context": {"userMessage": "필요할까요?"}}))
    assert route["agent"] == expected
    assert route["reasons"] == ([] if confidence >= 0.65 else ["jev_routing_failed"])


def test_jev_timeout_and_both_models_unavailable(monkeypatch, provider_runtime):
    provider_runtime.jev_api_key = SecretStr("fake-key")

    async def timeout(*args):
        raise TimeoutError

    async def unavailable(*args):
        raise graph.ProviderUnavailable

    monkeypatch.setattr(graph, "jev_decision", timeout)
    monkeypatch.setattr(graph, "openai_advice", timeout)
    monkeypatch.setattr(graph, "claude_advice", unavailable)
    response = asyncio.run(graph.generate({"userMessage": "필요할까요?"}))
    assert response.provider == "rule"
    assert response.reasons == [
        "jev_routing_failed",
        "openai_timeout",
        "claude_unavailable",
        "rule_response",
    ]
    assert [entry["provider"] for entry in response.provider_calls] == ["jev", "openai", "claude"]
    assert response.provider_calls[0]["outcome"] == "failed"


@pytest.mark.parametrize("valid", [True, False])
def test_claude_http_schema_validation_and_token_record(monkeypatch, provider_runtime, valid):
    provider_runtime.anthropic_api_key = SecretStr("fake-key")
    original = httpx.AsyncClient

    def reply(request):
        assert json.loads(request.content)["max_tokens"] == 700
        payload = (
            {
                "summary": "구매 이유를 살펴봐요",
                "questions": [],
                "buyReasons": [],
                "resistReasons": [],
                "action": "대안을 기록해요",
            }
            if valid
            else {"summary": "missing"}
        )
        return httpx.Response(
            200,
            json={
                "content": [{"name": "submit_advice", "input": payload}],
                "usage": {"input_tokens": 7, "output_tokens": 8},
            },
        )

    monkeypatch.setattr(
        graph.httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(reply))
    )
    response = asyncio.run(graph.generate({"userMessage": "필요할까요?"}))
    assert response.provider == ("claude" if valid else "rule")
    attempt = response.provider_calls[-1]
    assert attempt["tokenInput"] == 7
    assert attempt["tokenOutput"] == 8
    assert attempt["outcome"] == ("succeeded" if valid else "failed")


@pytest.mark.parametrize(
    "usage,known",
    [
        (None, False),
        ({}, False),
        ({"input_tokens": 0}, False),
        ({"input_tokens": 0, "output_tokens": 0}, True),
    ],
)
def test_missing_usage_is_distinct_from_actual_zero(monkeypatch, provider_runtime, usage, known):
    from app.core.config import ProviderPrice

    provider_runtime.openai_api_key = SecretStr("fake-key")
    provider_runtime.ai_provider_prices = {
        "openai:mock": ProviderPrice(input_per_million=1, output_per_million=2)
    }

    class FakeOpenAI:
        def __init__(self, **kwargs):
            pass

        def with_structured_output(self, *args, **kwargs):
            return self

        async def ainvoke(self, messages):
            return {
                "parsed": Advice(
                    summary="구매를 점검해요",
                    questions=[],
                    buyReasons=[],
                    resistReasons=[],
                    action="기록해요",
                ),
                "raw": SimpleNamespace(usage_metadata=usage),
            }

    monkeypatch.setattr(graph, "ChatOpenAI", FakeOpenAI)
    response = asyncio.run(graph.generate({"userMessage": "필요할까요?"}))
    attempt = response.provider_calls[0]
    assert attempt["tokensKnown"] is known
    assert attempt["estimatedCostUsd"] == (0 if known else None)
    assert attempt["tokenOutput"] == (0 if known else None)
