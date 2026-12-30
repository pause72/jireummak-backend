"""추가 개인정보 패턴의 마스킹·오탐·실제 저장·출력 폴백 회귀 검증."""

import json
from uuid import uuid4

import pytest
from test_firestore_emulator import headers, result
from test_firestore_emulator import local_firebase as local_firebase
from test_review_regressions import grant
from test_service_budget import ledger, prepare
from test_service_budget import service_budget as service_budget

from app.coaching.agents import graph
from app.coaching.agents.guardrails import safe_output
from app.coaching.context import decision_context, item_context
from app.coaching.contracts import Advice
from app.core.privacy import contains_private, mask_private

PRIVATE = [
    "tel010-1234-5678",
    "VISA4111111111111111",
    "card1111 2222 3333 4444",
    "account12345678901234",
    "900101-1234567",
    "주민번호 900101.1234567입니다",
    "900101 1234567",
    "9001011234567",
    "계좌번호: 123-45-678901",
    "계좌번호는 1234567890입니다",
    "신한은행 123-456-789012",
    "카카오뱅크 3333-01-1234567",
    "입금 계좌: 국민은행 123456-78-901234",
    "서울특별시 강남구 테헤란로 123 101동 202호",
    "서울시 강남구 역삼동 123-45 한빛아파트 101동 202호",
    "경기도 성남시 분당구 판교역로166번길 10 3층",
    "부산광역시 해운대구 우동 123-4",
    "주소: 테헤란로 123 101동 202호",
    "배송지는 역삼동 123-45 301호",
    "강남구 테헤란로 123 101동 202호",
    "성남시 분당구 판교역로166번길 10",
    "주소: 테헤란로123 101동202호",
    "서울특별시 강남구 테헤란로123",
]
NORMAL = [
    "가격 849000원",
    "예산은 1,000,000원입니다",
    "가격은 1000000000000원",
    "가격 1,000,000,000,000원",
    "할인율 10%, 가격 849,000원",
    "모델번호 SM-S928N, WH-1000XM6",
    "상품번호 SKU1234567890123A",
    "맥북프로 16인치",
    "서울우유 1000ml",
    "가로 100 세로 200 높이 30",
    "2026-12-30에 다시 비교해요",
    "서울 강남구에서 사용하고 싶어요",
    "계좌이체 할인 10%가 있어요",
]


@pytest.mark.parametrize("text", PRIVATE)
def test_new_private_formats_are_masked_consistently(text):
    masked = mask_private(text)
    assert "[개인정보]" in masked
    assert contains_private(text)
    assert mask_private(masked) == masked
    assert not contains_private(masked)
    for field in ("name", "category", "reason"):
        assert item_context({field: text})[field] == masked
    for field in ("decisionReason", "buyReasons", "resistReasons"):
        context = decision_context({field: [text] if field != "decisionReason" else text})
        assert text not in context
        assert "[개인정보]" in context


@pytest.mark.parametrize("text", NORMAL)
def test_prices_dates_and_product_identifiers_remain_unchanged(text):
    assert mask_private(text) == text
    assert not contains_private(text)
    assert safe_output(result().advice.model_copy(update={"summary": text}))


@pytest.mark.parametrize("field", list(Advice.model_fields))
@pytest.mark.parametrize(
    "text",
    ["900101-1234567", "계좌번호 123-45-678901", "서울 강남구 테헤란로 123 101동 202호"],
)
def test_extended_private_output_is_rejected_in_every_field(field, text):
    data = result().advice.model_dump()
    data[field] = [text] if isinstance(data[field], list) else text
    assert not safe_output(Advice.model_validate(data))


@pytest.mark.parametrize("task", ["coaching", "reflection", "insight", "question_recommendation"])
def test_private_context_is_masked_before_model_and_question_storage(
    service_budget, monkeypatch, task, caplog
):
    (client, ref, user, _, _), _, _, _ = service_budget
    body = prepare(client, ref, user, task=task)
    secret = "계좌번호 123-45-678901, 서울 강남구 테헤란로 123 101동 202호, 900101-1234567"
    body["userMessage"] = "구매를 고민하고 있어요. " + secret
    ref.collection("wishItems").document("sample").update(
        {"reason": secret, "decisionReason": secret, "category": "전자기기"}
    )
    if task in {"coaching", "question_recommendation"}:
        from datetime import UTC, datetime, timedelta

        ref.collection("wishItems").document("sample").update(
            {"status": "waiting", "expiresAt": datetime.now(UTC) + timedelta(hours=72)}
        )
    original = graph.openai_advice
    outgoing = []

    async def observed(prompt, context):
        outgoing.append(context)
        return await original(prompt, context)

    monkeypatch.setattr(graph, "openai_advice", observed)
    auth = headers(user)
    response = client.post("/v1/agent/advice", headers=auth, json=body)
    assert response.status_code == 200, response.text
    saved = ref.collection("aiCoaching").document(response.json()["adviceId"]).get().to_dict()
    assert saved["userMessage"] == mask_private(body["userMessage"])
    assert outgoing and "[개인정보]" in outgoing[0]
    for raw in ("123-45-678901", "테헤란로", "101동", "202호", "900101-1234567"):
        assert raw not in json.dumps(outgoing, ensure_ascii=False)
        assert raw not in str(saved)
        assert raw not in caplog.text
    assert client.post("/v1/agent/advice", headers=auth, json=body).json() == response.json()
    assert len(outgoing) == 1
    changed = {**body, "userMessage": body["userMessage"].replace("123-45-678901", "123-45-678902")}
    assert mask_private(changed["userMessage"]) == mask_private(body["userMessage"])
    conflict = client.post("/v1/agent/advice", headers=auth, json=changed)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_feedback_masks_private_comment_without_losing_idempotency(local_firebase):
    from app.coaching.contracts import AdviceRequest
    from app.coaching.store import CoachingStore

    client, ref, user, _, _ = local_firebase
    grant(client, user)
    ref.collection("wishItems").document("sample").set({"status": "decided"})
    store = CoachingStore(ref.id)
    key = str(uuid4())
    claim = store.claim(key, AdviceRequest(adviceType="reflection", wishItemId="sample"))
    store.finish(key, claim.token, result("rule"))
    original = "계좌번호 123-45-678901, 주소: 테헤란로 123 101동 202호"
    auth = headers(user)
    body = {"adviceId": key, "rating": "helpful", "comment": original}
    first = client.post("/v1/agent/feedback", headers=auth, json=body)
    assert first.status_code == 200, first.text
    saved = ref.collection("aiFeedback").document(key).get().to_dict()
    assert saved["comment"] == mask_private(original)
    assert client.post("/v1/agent/feedback", headers=auth, json=body).json() == first.json()
    changed = {**body, "comment": original.replace("123-45-678901", "123-45-678902")}
    assert mask_private(changed["comment"]) == mask_private(original)
    conflict = client.post("/v1/agent/feedback", headers=auth, json=changed)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.parametrize("unsafe_claude", [False, True])
def test_private_model_output_falls_back_without_saving_private_text(
    service_budget, monkeypatch, unsafe_claude
):
    (client, ref, user, _, _), _, observed, db = service_budget
    body = prepare(client, ref, user)
    original_openai = graph.ChatOpenAI

    class PrivateOpenAI(original_openai):
        async def ainvoke(self, messages):
            response = await super().ainvoke(messages)
            response["parsed"] = response["parsed"].model_copy(
                update={"action": "계좌번호 123-45-678901"}
            )
            return response

    monkeypatch.setattr(graph, "ChatOpenAI", PrivateOpenAI)
    if unsafe_claude:
        original_claude = graph.claude_advice

        async def claude(*args):
            advice, model, tokens_in, tokens_out = await original_claude(*args)
            return (
                advice.model_copy(update={"action": "주소: 테헤란로 123"}),
                model,
                tokens_in,
                tokens_out,
            )

        monkeypatch.setattr(graph, "claude_advice", claude)
    response = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["provider"] == ("rule" if unsafe_claude else "claude")
    assert data["usageCharged"] is (not unsafe_claude)
    assert "output_guardrail_failed" in data["fallbackReasons"]
    saved = ref.collection("aiCoaching").document(data["adviceId"]).get().to_dict()
    assert "123-45-678901" not in str(saved) and "테헤란로" not in str(saved)
    assert observed["calls"] == ["openai", "claude"]
    assert ledger(db).get().to_dict()["allocatedMicros"] == 300000
    for entry in ref.collection("usage").stream():
        assert entry.to_dict()["successCount"] == int(not unsafe_claude)
        assert entry.to_dict()["reservationCount"] == 0
