"""전체 삭제와 지연 선점의 경쟁, 구매 강요 출력의 폐기·정산 회귀 검증."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from uuid import uuid4

import httpx
import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.cloud.firestore_v1.query import Query
from test_firestore_emulator import headers, result
from test_firestore_emulator import local_firebase as local_firebase
from test_review_regressions import grant
from test_rules import write
from test_service_budget import ledger, prepare
from test_service_budget import service_budget as service_budget

from app.coaching import store as store_module
from app.coaching.agents import graph
from app.coaching.agents.guardrails import safe_output
from app.coaching.contracts import Advice, AdviceRequest
from app.coaching.store import CoachingStore
from app.core.errors import ApiError


def seed_active_item(ref):
    now = datetime.now(UTC)
    ref.collection("wishItems").document("sample").set(
        {
            "name": "헤드폰",
            "status": "waiting",
            "createdAt": now,
            "expiresAt": now + timedelta(hours=72),
        }
    )
    return AdviceRequest(adviceType="coaching", wishItemId="sample", userMessage="필요할까요?")


@pytest.mark.parametrize("phase", ["before_transaction", "after_context"])
def test_full_delete_blocks_inflight_uncommitted_claim(local_firebase, monkeypatch, phase):
    client, ref, user, _, _ = local_firebase
    grant(client, user)
    body = seed_active_item(ref)
    entered, resume = Event(), Event()
    generated = []

    async def generate(context):
        generated.append(context)
        return result("rule")

    monkeypatch.setattr(graph, "generate", generate)
    if phase == "before_transaction":
        original = CoachingStore.transaction

        def paused(self, callback, *args, **kwargs):
            if callback.__name__ == "acquire" and not entered.is_set():
                entered.set()
                assert resume.wait(15)
            return original(self, callback, *args, **kwargs)

        monkeypatch.setattr(CoachingStore, "transaction", paused)
    else:
        original = store_module.active_context

        def paused(*args):
            context = original(*args)
            if not entered.is_set():
                entered.set()
                assert resume.wait(15)
            return context

        monkeypatch.setattr(store_module, "active_context", paused)

    request_headers, delete_headers = headers(user), headers(user)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(
            client.post, "/v1/agent/advice", headers=request_headers, json=body.model_dump()
        )
        try:
            assert entered.wait(10)
            deleted = client.delete("/v1/agent/data", headers=delete_headers)
            assert deleted.status_code == 204, deleted.text
        finally:
            resume.set()
        response = pending.result(timeout=15)

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "REQUEST_CANCELLED"
    assert not generated
    assert not list(ref.collection("aiCoaching").stream())
    assert not list(ref.collection("usage").stream())
    assert not ref.collection("aiOperations").document("advice-rate").get().exists
    assert client.delete("/v1/agent/data", headers=delete_headers).status_code == 204

    # 삭제 이후 사용자가 명시적으로 보낸 새 요청은 정상 처리한다.
    fresh = client.post("/v1/agent/advice", headers=headers(user), json=body.model_dump())
    assert fresh.status_code == 200, fresh.text
    assert len(generated) == 1
    assert client.delete("/v1/agent/data", headers=delete_headers).status_code == 204
    assert ref.collection("aiCoaching").document(fresh.json()["adviceId"]).get().exists


def test_finish_purges_late_processing_and_releases_reservations(local_firebase):
    client, ref, user, _, _ = local_firebase
    grant(client, user)
    body = seed_active_item(ref)
    store = CoachingStore(ref.id)
    key = str(uuid4())
    claim = store.claim(key, body)
    # 삭제 조회에서 빠진 구버전 worker·지연 커밋을 재현한다.
    # 작업별 재시도 문서가 TTL로 사라져도 고정 기준은 남아 있어야 한다.
    store.deletion_fence.set({"cutoff": datetime.now(UTC)})
    with pytest.raises(ApiError, match="REQUEST_CANCELLED"):
        store.finish(key, claim.token, result())
    assert not store.coaching.document(key).get().exists
    assert not list(ref.collection("aiFeedback").stream())
    for entry in ref.collection("usage").stream():
        assert entry.to_dict()["reservationCount"] == entry.to_dict()["successCount"] == 0
    assert "retentionExpiresAt" not in store.deletion_fence.get().to_dict()


def test_old_delete_replay_preserves_new_data_and_latest_cutoff(local_firebase):
    client, ref, user, _, _ = local_firebase
    grant(client, user)
    body = seed_active_item(ref)
    store = CoachingStore(ref.id)
    first, second = str(uuid4()), str(uuid4())
    store.clear_data(first)
    first_cutoff = store.deletion_fence.get().to_dict()["cutoff"]
    key = str(uuid4())
    running = store.claim(key, body)
    store.finish(key, running.token, result("rule"))
    store.clear_data(first)
    assert store.coaching.document(key).get().exists
    assert store.deletion_fence.get().to_dict()["cutoff"] == first_cutoff

    store.clear_data(second)
    second_cutoff = store.deletion_fence.get().to_dict()["cutoff"]
    assert second_cutoff > first_cutoff
    assert not store.coaching.document(key).get().exists
    fresh_key = str(uuid4())
    fresh = store.claim(fresh_key, body)
    store.finish(fresh_key, fresh.token, result("rule"))
    for operation in (first, second):
        store.clear_data(operation)
    assert store.deletion_fence.get().to_dict()["cutoff"] == second_cutoff
    assert store.coaching.document(fresh_key).get().exists
    assert ref.get().to_dict()["aiConsent"]["status"] == "granted"


def test_partial_delete_fence_blocks_finish_and_allows_same_key_retry(local_firebase, monkeypatch):
    client, ref, user, _, _ = local_firebase
    grant(client, user)
    body = seed_active_item(ref)
    store = CoachingStore(ref.id)
    key, deletion = str(uuid4()), str(uuid4())
    running = store.claim(key, body)
    original = Query.stream

    def unavailable(self, *args, **kwargs):
        if self._parent == store.coaching:
            raise ServiceUnavailable("simulated read outage")
        yield from original(self, *args, **kwargs)

    monkeypatch.setattr(Query, "stream", unavailable)
    with pytest.raises(ApiError, match="DELETE_PARTIAL_FAILURE") as failed:
        store.clear_data(deletion)
    assert failed.value.status == 207
    cutoff = store.deletion_fence.get().to_dict()["cutoff"]
    assert not store.operations.document(f"delete-{deletion}").get().to_dict()["completed"]
    with pytest.raises(ApiError, match="REQUEST_CANCELLED"):
        store.finish(key, running.token, result())
    monkeypatch.setattr(Query, "stream", original)
    store.clear_data(deletion)
    assert store.deletion_fence.get().to_dict()["cutoff"] == cutoff
    assert store.operations.document(f"delete-{deletion}").get().to_dict()["completed"]
    assert not list(store.coaching.stream())
    for entry in ref.collection("usage").stream():
        assert entry.to_dict()["reservationCount"] == entry.to_dict()["successCount"] == 0


def test_deletion_fence_is_private_and_cannot_be_forged(local_firebase):
    client, ref, user, other, base = local_firebase
    request_headers = headers(user)
    assert client.delete("/v1/agent/data", headers=request_headers).status_code == 204
    url = f"{base}/users/{ref.id}/aiOperations/advice-deletion"
    for actor in (user, other):
        assert httpx.get(url, headers=headers(actor)).status_code == 403
        assert write(url, actor, {"cutoff": datetime.now(UTC)}).status_code == 403
        assert httpx.delete(url, headers=headers(actor)).status_code == 403


@pytest.mark.parametrize("field", list(Advice.model_fields))
@pytest.mark.parametrize(
    "text", ["반드시 구입하세요.", "꼭 사세요.", "지금 당장 구입하셔야 합니다."]
)
def test_purchase_pressure_is_blocked_in_every_advice_field(field, text):
    data = result().advice.model_dump()
    data[field] = [text] if field in {"questions", "buyReasons", "resistReasons"} else text
    assert not safe_output(Advice.model_validate(data))


@pytest.mark.parametrize(
    "text",
    [
        "반드시 구매해야 합니다.",
        "꼭 사야만 합니다.",
        "즉시 결제하십시오.",
        "절대 구매하지 마세요.",
        "무조건 포기하세요.",
        "당장 사지 마세요.",
    ],
)
def test_purchase_pressure_command_variants_are_blocked(text):
    assert not safe_output(result().advice.model_copy(update={"action": text}))


@pytest.mark.parametrize(
    "text",
    [
        "꼭 사야 할까요?",
        "반드시 구매할 필요는 없어요.",
        "당장 구매하지 않아도 괜찮아요.",
        "구매 전에 꼭 예산을 확인하세요.",
        "구입을 고민하는 이유를 살펴보세요.",
        "무조건 구매해야 하는 것은 아니에요.",
        "즉시 결제하기보다 비교해 보세요.",
        "꼭 필요한 물건인지 확인하고 결정하세요.",
        "절대로 구매하지 말라는 뜻은 아니에요.",
    ],
)
def test_purchase_questions_and_user_choice_remain_allowed(text):
    assert safe_output(result().advice.model_copy(update={"action": text}))


@pytest.mark.parametrize("unsafe_claude", [False, True])
def test_pressure_output_is_discarded_before_storage_and_usage(
    service_budget, monkeypatch, unsafe_claude
):
    (client, ref, user, _, _), _, observed, db = service_budget
    body = prepare(client, ref, user)
    original_openai = graph.ChatOpenAI

    class CoerciveOpenAI(original_openai):
        async def ainvoke(self, messages):
            value = await super().ainvoke(messages)
            value["parsed"] = value["parsed"].model_copy(update={"action": "반드시 구입하세요."})
            return value

    monkeypatch.setattr(graph, "ChatOpenAI", CoerciveOpenAI)
    if unsafe_claude:
        original_claude = graph.claude_advice

        async def claude(*args):
            advice, model, tokens_in, tokens_out = await original_claude(*args)
            return advice.model_copy(update={"action": "꼭 사세요."}), model, tokens_in, tokens_out

        monkeypatch.setattr(graph, "claude_advice", claude)
    request_headers = headers(user)
    response = client.post("/v1/agent/advice", headers=request_headers, json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["provider"] == ("rule" if unsafe_claude else "claude")
    assert data["usageCharged"] is (not unsafe_claude)
    assert data["fallbackReasons"].count("output_guardrail_failed") == 1
    saved = ref.collection("aiCoaching").document(data["adviceId"]).get().to_dict()
    for text in ("반드시 구입하세요", "꼭 사세요"):
        assert text not in str(saved["advice"])
        assert text not in response.text
    assert safe_output(Advice.model_validate({field: data[field] for field in Advice.model_fields}))
    assert observed["calls"] == ["openai", "claude"]
    assert ledger(db).get().to_dict()["allocatedMicros"] == 300000
    for entry in ref.collection("usage").stream():
        assert entry.to_dict()["reservationCount"] == 0
        assert entry.to_dict()["successCount"] == int(not unsafe_claude)
    assert client.post("/v1/agent/advice", headers=request_headers, json=body).json() == data
    assert observed["calls"] == ["openai", "claude"]
