"""실제 SDK의 HTTP 응답 파싱 실패와 폴백·저장·사용량 회귀 검증."""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient, Client, MockTransport, Response
from langchain_openai import ChatOpenAI
from pydantic import SecretStr
from test_firestore_emulator import headers
from test_firestore_emulator import local_firebase as local_firebase
from test_openai_luna import luna_client as luna_client
from test_openai_luna import payload
from test_service_budget import ledger, prepare
from test_service_budget import service_budget as service_budget

from app.coaching.agents import graph

TASKS = ["coaching", "reflection", "insight", "question_recommendation"]
CASES = ["invalid_json", "empty_choices"]


def malformed_response(case, canary):
    if case == "invalid_json":
        return Response(
            200,
            text=f"<html>{canary}</html>",
            headers={"content-type": "application/json"},
        )
    return Response(
        200,
        json={
            "id": "chatcmpl-empty-choices",
            "object": "chat.completion",
            "created": 0,
            "model": "gpt-6-luna",
            "choices": [],
            "system_fingerprint": canary,
            # SDK가 결과를 돌려주지 못했으므로 이 수치를 관측된 사용량으로 추측하지 않는다.
            "usage": {"prompt_tokens": 2000, "completion_tokens": 700, "total_tokens": 2700},
        },
    )


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("task", TASKS)
def test_sdk_envelope_parsing_failure_uses_existing_claude_fallback(
    luna_client, caplog, case, task
):
    _, requests, fallbacks, run = luna_client
    canary = "private-openai-envelope-never-log"
    with caplog.at_level(logging.INFO, logger="app.coaching.agents.runtime"):
        result = run(lambda request: malformed_response(case, canary), advice_type=task)
    assert result.provider == "claude"
    assert result.reasons.count("openai_schema_invalid") == 1
    assert "rule_response" not in result.reasons
    assert len(requests) == len(fallbacks) == 1
    failed, succeeded = result.provider_calls
    assert failed["provider"] == "openai" and failed["outcome"] == "failed"
    assert failed["tokenInput"] is failed["tokenOutput"] is None
    assert failed["tokensKnown"] is False and failed["estimatedCostUsd"] is None
    assert succeeded["provider"] == "claude" and succeeded["outcome"] == "succeeded"
    assert canary not in str(result) and canary not in caplog.text


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("task", TASKS)
@pytest.mark.parametrize("claude_available", [True, False])
def test_sdk_parse_failure_finishes_with_fallback_and_atomic_usage(
    service_budget, monkeypatch, caplog, case, task, claude_available
):
    (client, ref, user, _, _), settings, _, db = service_budget
    settings.openai_model = "gpt-6-luna"
    # 고정 단가는 토큰 관측 여부와 관계없이 실제 호출 비용으로 계산할 수 있다.
    settings.ai_provider_prices["openai:gpt-6-luna"] = settings.ai_provider_prices[
        "openai:mock-openai"
    ]
    settings.jev_api_key = SecretStr("")
    body = prepare(client, ref, user, task=task)
    if task in {"coaching", "question_recommendation"}:
        ref.collection("wishItems").document("sample").update(
            {"status": "waiting", "expiresAt": datetime.now(UTC) + timedelta(hours=72)}
        )
    generate = graph.generate
    canary = "private-provider-envelope-never-store"
    calls = []

    def claude_reply(request):
        assert request.url.host == "api.anthropic.com"
        calls.append("claude")
        if not claude_available:
            return Response(503, json={"error": {"message": canary}})
        return Response(
            200,
            json={
                "content": [{"name": "submit_advice", "input": payload()}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )

    class OfflineAsyncClient(AsyncClient):
        def __init__(self, **kwargs):
            # SDK의 isinstance 검사도 통과하는 클라이언트로 두 제공자의 네트워크를 막는다.
            kwargs.setdefault("transport", MockTransport(claude_reply))
            kwargs.setdefault("trust_env", False)
            super().__init__(**kwargs)

    monkeypatch.setattr(graph.httpx, "AsyncClient", OfflineAsyncClient)

    def openai_reply(request):
        assert request.url == "https://api.openai.com/v1/chat/completions"
        calls.append("openai")
        return malformed_response(case, canary)

    async def sdk_generate(context):
        with Client(transport=MockTransport(openai_reply), trust_env=False) as sync_client:
            async with OfflineAsyncClient(transport=MockTransport(openai_reply)) as async_client:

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
    expected_provider = "claude" if claude_available else "rule"
    assert data["provider"] == expected_provider
    assert data["status"] == "completed" and data["adviceType"] == task
    assert data["usageCharged"] is claude_available
    assert data["modelFallbackUsed"] is True
    assert data["routingFallbackUsed"] is (task == "coaching")
    assert data["fallbackReasons"].count("openai_schema_invalid") == 1
    assert ("rule_response" in data["fallbackReasons"]) is (not claude_available)
    assert ("claude_unavailable" in data["fallbackReasons"]) is (not claude_available)
    saved = ref.collection("aiCoaching").document(data["adviceId"]).get().to_dict()
    assert saved["status"] == "completed" and saved["provider"] == expected_provider
    assert "errorCode" not in saved and saved["usagePeriods"] == []
    assert len(saved["providerCalls"]) == 2
    failed, final = saved["providerCalls"]
    assert failed["provider"] == "openai" and failed["outcome"] == "failed"
    assert failed["tokenInput"] is failed["tokenOutput"] is None
    assert failed["tokensKnown"] is False and failed["estimatedCostUsd"] == 0.1
    assert final["provider"] == "claude"
    assert final["outcome"] == ("succeeded" if claude_available else "failed")
    assert calls == ["openai", "claude"]
    # 실패한 호출의 공용 배정액은 환급하지 않고, 사용자 횟수만 최종 제공자로 정산한다.
    allocation = ledger(db).get().to_dict()
    assert allocation["allocatedMicros"] == 300000 and allocation["callCount"] == 2
    assert sum(call["budgetAllocatedMicros"] for call in saved["providerCalls"]) == 300000
    assert len(list(ref.collection("usage").stream())) == 2
    for snapshot in ref.collection("usage").stream():
        usage = snapshot.to_dict()
        assert usage["reservationCount"] == 0
        assert usage["successCount"] == int(claude_available)
    assert client.post("/v1/agent/advice", headers=auth, json=body).json() == data
    assert calls == ["openai", "claude"]
    assert ledger(db).get().to_dict() == allocation
    for snapshot in ref.collection("usage").stream():
        assert snapshot.to_dict()["successCount"] == int(claude_available)
        assert snapshot.to_dict()["reservationCount"] == 0
    assert canary not in str(saved) and canary not in response.text and canary not in caplog.text
