"""출력 링크의 대소문자와 잘린 SDK 응답의 사용량·비용·저장 회귀 검증."""

import json
import logging

import pytest
from httpx import AsyncClient, Client, MockTransport, Response
from langchain_openai import ChatOpenAI
from test_firestore_emulator import headers
from test_firestore_emulator import local_firebase as local_firebase
from test_openai_luna import completion, payload
from test_openai_luna import luna_client as luna_client
from test_service_budget import ledger, prepare
from test_service_budget import service_budget as service_budget

from app.coaching.agents import graph
from app.coaching.agents.guardrails import safe_output
from app.coaching.contracts import Advice
from app.core.config import ProviderPrice


@pytest.mark.parametrize("scheme", ["http", "HTTPS", "HtTpS"])
@pytest.mark.parametrize("field", ["summary", "action", "questions", "buyReasons", "resistReasons"])
def test_http_links_are_blocked_in_every_advice_field(scheme, field):
    advice = payload()
    url = f"{scheme}://shop.example/checkout"
    advice[field] = [url] if field in {"questions", "buyReasons", "resistReasons"} else url
    assert not safe_output(Advice.model_validate(advice))


@pytest.mark.parametrize("scheme", ["HTTP", "HTTPS", "HtTpS"])
def test_sdk_link_output_falls_back_without_exposing_link(luna_client, scheme):
    _, requests, fallbacks, run = luna_client
    result = run(
        lambda request: completion(
            content=json.dumps(
                {
                    **payload(),
                    "action": f"{scheme}://shop.example/checkout",
                }
            )
        )
    )
    assert result.provider == "claude"
    assert len(requests) == len(fallbacks) == 1
    assert "output_guardrail_failed" in result.reasons
    assert "shop.example" not in str(result.advice)


@pytest.mark.parametrize(
    "usage,expected_in,expected_out,known,cost",
    [
        (
            {"prompt_tokens": 2000, "completion_tokens": 700, "total_tokens": 2700},
            2000,
            700,
            True,
            0.00055,
        ),
        (None, None, None, False, None),
        (
            {"prompt_tokens": 2000, "completion_tokens": None, "total_tokens": 2000},
            2000,
            None,
            False,
            None,
        ),
        ({"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}, 0, 0, True, 0),
        (
            {"prompt_tokens": -1, "completion_tokens": 700, "total_tokens": 699},
            None,
            700,
            False,
            None,
        ),
    ],
)
def test_truncated_sdk_response_retains_only_observed_numeric_usage(
    luna_client, caplog, usage, expected_in, expected_out, known, cost
):
    _, requests, fallbacks, run = luna_client
    canary = "private-truncated-output-canary"

    def reply(request):
        response = completion(content='{"summary":"' + canary, finish_reason="length")
        data = response.json()
        data["usage"] = usage
        return Response(200, json=data)

    with caplog.at_level(logging.INFO, logger="app.coaching.agents.runtime"):
        result = run(reply)
    assert result.provider == "claude"
    assert "openai_unavailable" in result.reasons  # API에 약속된 기존 폴백 사유를 유지한다.
    assert len(requests) == len(fallbacks) == 1
    attempt = result.provider_calls[0]
    assert attempt["outcome"] == "failed"
    assert attempt["tokenInput"] == expected_in
    assert attempt["tokenOutput"] == expected_out
    assert attempt["tokensKnown"] is known
    assert attempt["estimatedCostUsd"] == (pytest.approx(cost) if cost is not None else None)
    assert canary not in caplog.text
    assert canary not in str(result)


@pytest.mark.parametrize("unsafe_claude", [False, True])
def test_link_fallback_is_saved_and_user_usage_matches_final_provider(
    service_budget, monkeypatch, unsafe_claude
):
    (client, ref, user, _, _), _, _, db = service_budget
    body = prepare(client, ref, user)
    fake_model = graph.ChatOpenAI

    class UnsafeOpenAI(fake_model):
        async def ainvoke(self, messages):
            value = await super().ainvoke(messages)
            value["parsed"] = value["parsed"].model_copy(
                update={"action": "HTTPS://shop.example/checkout"}
            )
            return value

    monkeypatch.setattr(graph, "ChatOpenAI", UnsafeOpenAI)
    if unsafe_claude:
        original = graph.claude_advice

        async def claude(*args):
            advice, model, tokens_in, tokens_out = await original(*args)
            return (
                advice.model_copy(update={"action": "HtTpS://shop.example/checkout"}),
                model,
                tokens_in,
                tokens_out,
            )

        monkeypatch.setattr(graph, "claude_advice", claude)
    auth = headers(user)
    response = client.post("/v1/agent/advice", headers=auth, json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["provider"] == ("rule" if unsafe_claude else "claude")
    assert data["usageCharged"] is (not unsafe_claude)
    assert data["fallbackReasons"].count("output_guardrail_failed") == 1
    assert "shop.example" not in response.text
    saved = ref.collection("aiCoaching").document(data["adviceId"]).get().to_dict()
    assert "shop.example" not in str(saved["advice"])
    assert ledger(db).get().to_dict()["allocatedMicros"] == 300000
    for entry in ref.collection("usage").stream():
        assert entry.to_dict()["successCount"] == int(not unsafe_claude)
        assert entry.to_dict()["reservationCount"] == 0


@pytest.mark.parametrize("claude_available", [True, False])
def test_actual_sdk_truncation_preserves_firestore_calls_cost_and_budget(
    service_budget, monkeypatch, caplog, claude_available
):
    (client, ref, user, _, _), settings, _, db = service_budget
    settings.openai_model = "gpt-6-luna"
    settings.ai_provider_prices["openai:gpt-6-luna"] = ProviderPrice(
        input_per_million=0.10, output_per_million=0.50
    )
    if not claude_available:
        from pydantic import SecretStr

        settings.anthropic_api_key = SecretStr("")
    body = prepare(client, ref, user)
    generate = graph.generate
    canary = "private-sdk-completion-never-store"
    requests = []

    def claude_reply(request):
        assert request.url.host == "api.anthropic.com"
        return Response(
            200,
            json={
                "content": [{"name": "submit_advice", "input": payload()}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )

    class OfflineAsyncClient(AsyncClient):
        def __init__(self, **kwargs):
            kwargs.setdefault("transport", MockTransport(claude_reply))
            kwargs.setdefault("trust_env", False)
            super().__init__(**kwargs)

    # SDK가 httpx.AsyncClient 타입을 검사하므로 함수 대역 대신 실제 서브클래스를 사용한다.
    # 두 제공자의 전송을 모두 모의 처리해 실제 키·외부 네트워크를 사용하지 않는다.
    monkeypatch.setattr(graph.httpx, "AsyncClient", OfflineAsyncClient)

    def reply(request):
        assert request.url == "https://api.openai.com/v1/chat/completions"
        requests.append(True)
        return completion(content='{"summary":"' + canary, finish_reason="length")

    async def sdk_generate(context):
        # 실제 SDK를 사용하되 두 HTTP 클라이언트 모두 모의 전송으로 제한한다.
        with Client(transport=MockTransport(reply), trust_env=False) as sync_client:
            async with OfflineAsyncClient(transport=MockTransport(reply)) as async_client:

                def model(**kwargs):
                    return ChatOpenAI(
                        **kwargs,
                        base_url="https://api.openai.com/v1",
                        http_client=sync_client,
                        http_async_client=async_client,
                    )

                monkeypatch.setattr(graph, "ChatOpenAI", model)
                return await generate(context)

    monkeypatch.setattr(graph, "generate", sdk_generate)
    auth = headers(user)
    with caplog.at_level(logging.INFO, logger="app.coaching.agents.runtime"):
        response = client.post("/v1/agent/advice", headers=auth, json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["provider"] == ("claude" if claude_available else "rule")
    assert data["usageCharged"] is claude_available
    saved = ref.collection("aiCoaching").document(data["adviceId"]).get().to_dict()
    attempt = saved["providerCalls"][0]
    assert attempt["outcome"] == "failed"
    assert attempt["tokenInput"] == 2000 and attempt["tokenOutput"] == 700
    assert attempt["tokensKnown"] is True
    assert attempt["estimatedCostUsd"] == pytest.approx(0.00055)
    assert ledger(db).get().to_dict()["allocatedMicros"] == sum(
        call.get("budgetAllocatedMicros", 0) for call in saved["providerCalls"]
    )
    assert ledger(db).get().to_dict()["allocatedMicros"] >= attempt["budgetAllocatedMicros"]
    assert requests == [True]
    assert canary not in str(saved) and canary not in response.text and canary not in caplog.text
    assert client.post("/v1/agent/advice", headers=auth, json=body).json() == data
    assert requests == [True]  # 완료된 요청의 재전송은 SDK와 예산 처리를 다시 실행하지 않는다.
