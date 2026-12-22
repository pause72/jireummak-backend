import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import current_user
from app.coaching.agents import graph
from app.coaching.agents.guardrails import mask_private
from app.coaching.contracts import Advice, AdviceRequest
from app.coaching.store import expiry
from app.coaching.usage import periods, retention_end
from app.core.config import Settings
from app.main import app


def test_swagger_describes_auth_and_request_id_for_each_personalized_route():
    doc = TestClient(app).get("/openapi.json").json()
    assert "Try it out" in doc["info"]["description"]
    assert "security" not in doc["paths"]["/health"]["get"]
    for path, method in (
        ("/v1/agent/consent", "patch"),
        ("/v1/agent/advice", "post"),
        ("/v1/agent/feedback", "post"),
        ("/v1/agent/advice/{target_id}", "delete"),
        ("/v1/agent/data", "delete"),
        ("/v1/users/me/nickname", "patch"),
    ):
        operation = doc["paths"][path][method]
        header = next(p for p in operation["parameters"] if p["name"] == "X-Request-Id")
        assert header["in"] == "header" and header["required"]
        assert operation["security"] == [{"FirebaseIDToken": []}]
        error = operation["responses"]["422"]["content"]["application/json"]["schema"]
        assert error["$ref"] == "#/components/schemas/ErrorResponse"
    model = doc["components"]["schemas"]["AdviceRequest"]
    assert model["examples"][0]["adviceType"] == "coaching"
    assert "문서 ID" in model["properties"]["wishItemId"]["description"]


@pytest.fixture
def client():
    app.dependency_overrides[current_user] = lambda: "test-user"
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "body",
    [
        {"rating": "positive"},
        {"comment": "가" * 501},
        {"adviceId": "not-a-uuid"},
    ],
)
def test_invalid_feedback_is_rejected_before_storage(client, monkeypatch, body):
    def storage_called(uid):
        pytest.fail("잘못된 피드백은 저장소에 접근하지 않아야 한다.")

    monkeypatch.setattr("app.api.routes.CoachingStore", storage_called)
    response = client.post(
        "/v1/agent/feedback",
        headers={"X-Request-Id": str(uuid4())},
        json={"adviceId": str(uuid4()), "rating": "helpful", **body},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_INPUT"


def test_header_is_required(client):
    response = client.post(
        "/v1/agent/advice",
        json={
            "adviceType": "coaching",
            "wishItemId": "sample",
            "userMessage": "필요한가요?",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_REQUEST_ID"
    assert response.json()["error"]["requestId"] is None


def test_guardrail_is_applied_before_storage(client, monkeypatch):
    def storage_called(uid):
        pytest.fail("차단한 질문은 저장소에 접근하지 않아야 한다.")

    monkeypatch.setattr("app.api.routes.CoachingStore", storage_called)
    response = client.post(
        "/v1/agent/advice",
        headers={"X-Request-Id": str(uuid4())},
        json={"adviceType": "coaching", "wishItemId": "sample", "userMessage": "법률 자문"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "GUARDRAIL_BLOCKED"


def test_normalizes_input_and_masks_private_fields():
    body = AdviceRequest(adviceType="coaching", wishItemId="sample", userMessage="  e\u0301  ")
    assert body.userMessage == "é"
    assert mask_private("a@example.org, 010-1234-5678, 1111 2222 3333 4444") == (
        "[개인정보], [개인정보], [개인정보]"
    )


def test_legacy_expiry_and_seoul_quota_reset():
    now = datetime(2026, 12, 31, 15, tzinfo=UTC)
    assert expiry({"createdAt": now}) == now + timedelta(hours=72)
    assert expiry({"createdAt": now, "expiresAt": now}) == now
    assert expiry({"createdAt": now, "expiresAt": None}) is None
    daily, monthly = periods(now)
    assert daily[0] == "2027-01-01"
    assert monthly[0] == "2027-01"
    assert daily[2] == now + timedelta(days=1)
    assert retention_end(monthly[2]) == datetime(2028, 2, 29, 15, tzinfo=UTC)


def test_unsafe_openai_falls_back_and_sends_only_masked_fields(monkeypatch):
    async def unsafe(prompt, context):
        assert "token-abc" not in context and "a@example.org" not in context
        return (
            Advice(
                summary="당장 결제하세요",
                questions=[],
                buyReasons=[],
                resistReasons=[],
                action="구매하세요",
            ),
            "mock-openai",
            1,
            1,
        )

    async def safe(prompt, context):
        return (
            Advice(
                summary="구매 이유를 살펴봐요.",
                questions=["자주 사용할까요?"],
                buyReasons=[],
                resistReasons=[],
                action="대안을 비교해요.",
            ),
            "mock-claude",
            15,
            9,
        )

    monkeypatch.setattr(graph, "openai_advice", unsafe)
    monkeypatch.setattr(graph, "claude_advice", safe)
    monkeypatch.setattr(graph, "get_settings", lambda: Settings(_env_file=None, jev_api_key=""))
    result = asyncio.run(
        graph.generate(
            {
                "userMessage": "대안 있어요? a@example.org",
                "idToken": "token-abc",
            }
        )
    )
    assert result.provider == "claude"
    assert result.agent == "alternative"
    assert result.token_input == 15
    assert result.reasons == ["jev_routing_failed", "output_guardrail_failed"]


@pytest.mark.parametrize("advice_type", ["reflection", "insight", "question_recommendation"])
def test_p1_rule_fallback_uses_task_and_sends_only_approved_context(monkeypatch, advice_type):
    prompts = []

    async def unavailable(prompt, context):
        prompts.append((prompt, context))
        assert advice_type in context
        assert "a@example.org" not in context
        assert "private-user" not in context
        assert "rawHistory" not in context
        raise graph.ProviderUnavailable

    monkeypatch.setattr(graph, "openai_advice", unavailable)
    monkeypatch.setattr(graph, "claude_advice", unavailable)
    monkeypatch.setattr(graph, "get_settings", lambda: Settings(_env_file=None, jev_api_key=""))
    generated = asyncio.run(
        graph.generate(
            {
                "adviceType": advice_type,
                "userMessage": "",
                "reason": "a@example.org",
                "uid": "private-user",
                "rawHistory": [{"name": "private-name"}],
            }
        )
    )
    assert generated.provider == "rule"
    assert "rule_response" in generated.reasons
    assert graph.TASKS[advice_type] in prompts[0][0]
    assert generated.advice.questions
    assert "보류가 끝난 뒤" not in generated.advice.action


@pytest.mark.parametrize("advice_type", ["reflection", "insight", "question_recommendation"])
def test_p1_rejects_unsafe_question_before_storage(client, monkeypatch, advice_type):
    def storage_called(uid):
        pytest.fail("가드레일 실패 요청은 저장소를 호출하지 않아야 한다.")

    monkeypatch.setattr("app.api.routes.CoachingStore", storage_called)
    body = {"adviceType": advice_type, "userMessage": "투자 자문"}
    if advice_type == "reflection":
        body["wishItemId"] = "sample"
    response = client.post("/v1/agent/advice", headers={"X-Request-Id": str(uuid4())}, json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "GUARDRAIL_BLOCKED"
