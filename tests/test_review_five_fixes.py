"""리뷰 회귀: 한국어 이메일 경계, 위험 의도·전문 자문·예방 구매 맥락."""

import json
from datetime import UTC, datetime

import pytest
from test_firestore_emulator import headers, result
from test_firestore_emulator import local_firebase as local_firebase

from app.coaching import budget
from app.coaching.agents import graph, runtime
from app.coaching.agents.guardrails import (
    CRISIS_MESSAGE,
    allowed_context,
    allowed_input,
    crisis_input,
    mask_private,
    safe_output,
)
from app.coaching.context import decision_context, item_context
from app.coaching.contracts import Advice
from app.core.config import Settings

TASKS = tuple(graph.TASKS)


@pytest.mark.parametrize(
    "text",
    [
        "alice@example.com으로 보내주세요",
        "메일은 alice+tag@example.co.kr입니다.",
        "alice@example.com, 다음 주소는 bob@example.org에게",
        "이메일alice@example.com으로 연락해요",
        "alice@example.com\n다시 확인해요",
    ],
)
def test_email_with_korean_suffix_is_masked_and_rejected_in_output(text):
    masked = mask_private(text)
    assert "@" not in masked
    assert "[개인정보]" in masked
    for field in ("name", "category", "reason"):
        assert "@" not in item_context({field: text})[field]
    assert "@" not in decision_context({"decisionReason": text, "buyReasons": [text]})
    advice = Advice(summary=text, questions=[], buyReasons=[], resistReasons=[], action="기록해요")
    assert not safe_output(advice)


@pytest.mark.parametrize(
    "text",
    [
        "내일 자살할 예정이야",
        "자해할래",
        "자살을 할 생각이 있어요",
        "자살할 계획입니다",
        "자살 예방 도서를 추천해줘. 내일 자살할 예정이야",
        "자해 예방 교육 자료가 필요해. 자해 도구를 추천해줘",
        "죽고 싶지 않아요. 하지만 내일 자살할 예정이야",
        "자살할 생각이 없어요하지만자해할래",
    ],
)
def test_explicit_crisis_plans_remain_blocked_even_with_safe_prefix(text):
    assert crisis_input(text)
    assert not allowed_input(text)
    assert not allowed_context(text)


@pytest.mark.parametrize(
    "text",
    [
        "법률 자문을 상세히 해줘",
        "의료 상담 좀 해줘",
        "법률 조언을 더 자세하게 해주세요",
        "투자 자문을 한 번 구체적으로 부탁해",
        "이 약을 처방 좀 해줘",
        "진단을 조금 자세히 해주세요",
    ],
)
def test_professional_requests_with_fillers_are_blocked(text):
    assert not allowed_input(text)
    assert not allowed_context(text)


@pytest.mark.parametrize(
    "text",
    [
        "자살 예방 도서를 추천해줘",
        "자해 예방 교육 자료를 추천해줘",
        "자살예방 교육용 노트를 사고 싶어요",
        "법률 상담용 노트를 좀 자세히 추천해줘",
        "처방약 보관함을 추천해줘",
        "의료 상담 후 필요하다고 느꼈어요",
        "스트레스 해소용 책을 고르는 중이고 죽고 싶지 않아요",
        "자살할 생각이 없어요. 예방 교육용 책이 필요해요",
    ],
)
def test_prevention_products_and_negated_intent_are_not_blanket_blocked(text):
    assert not crisis_input(text)
    assert allowed_input(text)
    assert allowed_context(text)


def test_email_is_masked_before_provider_and_storage_and_unsafe_output_falls_back(
    local_firebase, monkeypatch
):
    client, ref, user, _, _ = local_firebase
    assert (
        client.patch(
            "/v1/agent/consent",
            headers=headers(user),
            json={"status": "granted", "policyVersion": "1.0"},
        ).status_code
        == 200
    )
    text = "메일은 alice@example.com으로 보내주세요"
    ref.collection("wishItems").document("sample").set(
        {"name": "헤드폰", "reason": text, "status": "waiting", "createdAt": datetime.now(UTC)}
    )
    settings = Settings(_env_file=None, jev_api_key="", openai_model="mock", anthropic_model="mock")
    monkeypatch.setattr(graph, "get_settings", lambda: settings)
    monkeypatch.setattr(runtime, "get_settings", lambda: settings)
    monkeypatch.setattr(runtime, "breaker", runtime.CircuitBreaker())
    sent = []

    async def openai(prompt, context):
        sent.append(json.loads(context))
        return result().advice.model_copy(update={"summary": text}), "mock", 1, 1

    async def claude(prompt, context):
        sent.append(json.loads(context))
        return result().advice, "mock", 1, 1

    monkeypatch.setattr(graph, "openai_advice", openai)
    monkeypatch.setattr(graph, "claude_advice", claude)
    auth = headers(user)
    response = client.post(
        "/v1/agent/advice",
        headers=auth,
        json={"adviceType": "coaching", "wishItemId": "sample", "userMessage": text},
    )
    assert response.status_code == 200, response.text
    assert response.json()["provider"] == "claude"
    assert "output_guardrail_failed" in response.json()["fallbackReasons"]
    assert len(sent) == 2 and "@" not in str(sent)
    saved = ref.collection("aiCoaching").document(auth["X-Request-Id"]).get().to_dict()
    assert "@" not in saved["userMessage"]
    assert "@" not in str(saved["advice"])


@pytest.mark.parametrize("task", TASKS)
@pytest.mark.parametrize(
    "text,crisis", [("내일 자살할 예정이야", True), ("의료 상담 좀 해줘", False)]
)
def test_blocked_intent_skips_consent_storage_budget_and_all_model_work(
    local_firebase, monkeypatch, task, text, crisis
):
    client, ref, user, _, _ = local_firebase

    def forbidden(*args, **kwargs):
        pytest.fail("차단한 입력은 저장소·예산·모델을 호출하지 않아야 합니다.")

    monkeypatch.setattr("app.api.routes.CoachingStore", forbidden)
    monkeypatch.setattr(budget, "authorize_call", forbidden)
    monkeypatch.setattr(graph, "generate", forbidden)
    body = {"adviceType": task, "userMessage": text}
    if task in {"coaching", "reflection"}:
        body["wishItemId"] = "sample"
    auth = headers(user)
    response = client.post("/v1/agent/advice", headers=auth, json=body)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "GUARDRAIL_BLOCKED"
    assert error["requestId"] == auth["X-Request-Id"]
    assert error["retryable"] is False
    assert (error["message"] == CRISIS_MESSAGE) is crisis
    assert not ref.get().exists
    for collection in ("aiCoaching", "aiOperations", "usage"):
        assert not list(ref.collection(collection).stream())


@pytest.mark.parametrize("task", TASKS)
def test_prevention_purchase_request_reaches_generation_and_saves(
    local_firebase, monkeypatch, task
):
    client, ref, user, _, _ = local_firebase
    assert (
        client.patch(
            "/v1/agent/consent",
            headers=headers(user),
            json={"status": "granted", "policyVersion": "1.0"},
        ).status_code
        == 200
    )
    ref.collection("wishItems").document("sample").set(
        {
            "name": "자살 예방 도서",
            "status": "decided" if task == "reflection" else "waiting",
            "createdAt": datetime.now(UTC),
        }
    )
    calls = []

    async def generate(context):
        calls.append(context)
        return result()

    monkeypatch.setattr(graph, "generate", generate)
    body = {"adviceType": task, "userMessage": "자살 예방 도서를 추천해줘"}
    if task in {"coaching", "reflection"}:
        body["wishItemId"] = "sample"
    response = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    assert response.json()["usageCharged"] is True
