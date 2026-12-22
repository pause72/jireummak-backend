"""로컬 Firebase Emulator에서 API, Firestore 트랜잭션, 보안 규칙을 함께 검증한다."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client
from google.cloud.firestore_v1.aggregation import AggregationQuery
from google.cloud.firestore_v1.query import Query
from google.cloud.firestore_v1.transaction import Transaction

from app.coaching import store as store_module
from app.coaching.agents import graph
from app.coaching.contracts import Advice, AdviceRequest, ConsentRequest
from app.coaching.store import CoachingStore
from app.coaching.usage import periods
from app.core.config import get_settings
from app.core.errors import ApiError
from app.jobs import account_cleanup, maintenance
from app.main import app


@pytest.fixture
def local_firebase(monkeypatch):
    auth_host = os.getenv("FIREBASE_AUTH_EMULATOR_HOST", "")
    firestore_host = os.getenv("FIRESTORE_EMULATOR_HOST", "")
    if not (
        auth_host.startswith(("127.0.0.1:", "localhost:"))
        and firestore_host.startswith(("127.0.0.1:", "localhost:"))
    ):
        pytest.skip("로컬 Firebase Auth와 Firestore Emulator가 필요합니다.")
    project = "demo-jireummak"
    monkeypatch.setenv("FIREBASE_PROJECT_ID", project)
    monkeypatch.setenv("AI_POLICY_VERSION", "1.0")
    monkeypatch.setenv("AI_QUOTA_ENABLED", "true")
    monkeypatch.setenv("AI_DAILY_LIMIT", "1")
    monkeypatch.setenv("AI_MONTHLY_LIMIT", "10")
    get_settings.cache_clear()
    db = Client(project=project, credentials=AnonymousCredentials())
    monkeypatch.setattr("app.coaching.store.firestore_client", lambda: db)
    monkeypatch.setattr("app.profiles.nicknames.firestore_client", lambda: db)
    endpoint = f"http://{auth_host}/identitytoolkit.googleapis.com/v1/accounts:signUp?key=emulator"
    credentials = [httpx.post(endpoint, json={"returnSecureToken": True}).json() for _ in range(2)]
    user, other = credentials
    uid = user["localId"]
    fs_url = f"http://{firestore_host}/v1/projects/{project}/databases/(default)/documents"
    yield TestClient(app), db.collection("users").document(uid), user, other, fs_url
    get_settings.cache_clear()


def headers(user: dict, request_id: str | None = None) -> dict:
    return {
        "Authorization": f"Bearer {user['idToken']}",
        "X-Request-Id": request_id or str(uuid4()),
    }


def result(provider="openai"):
    return graph.GeneratedAdvice(
        Advice(
            summary="구매 이유를 살펴봐요.",
            questions=["자주 사용할까요?"],
            buyReasons=[],
            resistReasons=[],
            action="대안을 비교해요.",
        ),
        "reflection",
        provider,
        "mock" if provider == "openai" else None,
        [] if provider == "openai" else ["rule_response"],
    )


def test_consent_rules_and_atomic_replay(local_firebase, monkeypatch):
    client, ref, user, other, fs_url = local_firebase
    now = datetime.now(UTC)
    uid = ref.id
    request_id = str(uuid4())
    auth = headers(user, request_id)
    body = {"adviceType": "coaching", "wishItemId": "sample", "userMessage": "정말 필요할까?"}
    wish = ref.collection("wishItems").document("sample")
    wish.set(
        {
            "name": "에어팟",
            "status": "waiting",
            "createdAt": now,
            "expiresAt": now + timedelta(days=3),
        }
    )
    calls = []

    async def generate(context):
        calls.append(context)
        return result()

    monkeypatch.setattr(graph, "generate", generate)
    assert client.post("/v1/agent/advice", headers=auth, json=body).status_code == 403
    profile = f"{fs_url}/users/{uid}"
    consent_write = httpx.patch(
        profile,
        headers=auth,
        json={"fields": {"aiConsent": {"stringValue": "forged"}}},
    )
    assert consent_write.status_code == 403
    assert (
        client.patch(
            "/v1/agent/consent",
            headers=headers(user),
            json={
                "status": "granted",
                "policyVersion": "1.0",
            },
        ).status_code
        == 200
    )
    assert httpx.get(profile, headers=headers(other)).status_code == 403
    assert client.post("/v1/agent/advice", headers=headers(other), json=body).status_code == 403

    first = client.post("/v1/agent/advice", headers=auth, json=body)
    assert first.status_code == 200, first.text
    assert first.json()["usageCharged"] is True
    assert first.json()["usage"]["dailyRemaining"] == 0
    assert len(calls) == 1
    second = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "QUOTA_EXCEEDED"
    assert "Retry-After" in second.headers
    assert len(list(ref.collection("aiCoaching").stream())) == 1

    wish.update({"expiresAt": now - timedelta(seconds=1)})
    replay = client.post("/v1/agent/advice", headers=auth, json=body)
    assert replay.json() == first.json()
    assert len(calls) == 1
    changed = client.post(
        "/v1/agent/advice", headers=auth, json={**body, "userMessage": "다른 질문"}
    )
    assert changed.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    expired = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert expired.json()["error"]["code"] == "WISH_ITEM_NOT_ACTIVE"
    saved = f"{profile}/aiCoaching/{request_id}"
    assert httpx.get(saved, headers=auth).status_code == 200
    assert httpx.get(saved, headers=headers(other)).status_code == 403
    assert httpx.delete(saved, headers=auth).status_code == 403
    daily = periods(now)[0][0]
    assert httpx.get(f"{profile}/usage/{daily}", headers=auth).status_code == 403

    delete_headers = headers(user)
    for _ in range(2):
        response = client.delete(f"/v1/agent/advice/{request_id}", headers=delete_headers)
        assert response.status_code == 204
    assert ref.collection("usage").document(daily).get().to_dict()["successCount"] == 1


def test_processing_lease_reclaim_and_delete(local_firebase):
    _, ref, user, _, _ = local_firebase
    store = CoachingStore(user["localId"])
    now = datetime.now(UTC)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    ref.collection("wishItems").document("sample").set(
        {
            "name": "테스트",
            "status": "waiting",
            "createdAt": now,
        }
    )
    body = AdviceRequest(adviceType="coaching", wishItemId="sample", userMessage="필요할까?")
    request_id = str(uuid4())
    first = store.claim(request_id, body)
    saved = ref.collection("aiCoaching").document(request_id)
    with pytest.raises(ApiError, match="REQUEST_PROCESSING"):
        store.claim(request_id, body)
    saved.update({"leaseExpiresAt": now - timedelta(seconds=1)})
    current = store.claim(request_id, body)
    assert first.token != current.token
    with pytest.raises(ApiError, match="REQUEST_CANCELLED"):
        store.finish(request_id, first.token, result())

    store.remove(request_id)
    assert saved.get().to_dict()["status"] == "cancelled"
    assert "userMessage" not in saved.get().to_dict()
    with pytest.raises(ApiError, match="REQUEST_CANCELLED"):
        store.finish(request_id, current.token, result())
    assert not saved.get().exists
    daily = ref.collection("usage").document(periods(now)[0][0])
    assert daily.get().to_dict()["reservationCount"] == 0


def test_concurrent_quota_revocation_and_rule_settlement(local_firebase):
    _, ref, user, _, _ = local_firebase
    store = CoachingStore(user["localId"])
    now = datetime.now(UTC)
    grant = ConsentRequest(status="granted", policyVersion="1.0")
    store.set_consent(str(uuid4()), grant)
    ref.collection("wishItems").document("sample").set(
        {"name": "테스트", "status": "waiting", "createdAt": now}
    )
    body = AdviceRequest(adviceType="coaching", wishItemId="sample", userMessage="필요할까?")

    def claim(key):
        try:
            return key, store.claim(key, body)
        except ApiError as error:
            return key, error

    with ThreadPoolExecutor(max_workers=2) as executor:
        claims = list(executor.map(claim, (str(uuid4()), str(uuid4()))))
    errors = [item for _, item in claims if isinstance(item, ApiError)]
    assert [error.code for error in errors] == ["QUOTA_EXCEEDED"]
    request_id, running = next(
        (key, item) for key, item in claims if not isinstance(item, ApiError)
    )
    store.set_consent(str(uuid4()), ConsentRequest(status="revoked"))
    store.set_consent(str(uuid4()), grant)
    with pytest.raises(ApiError, match="REQUEST_CANCELLED"):
        store.finish(request_id, running.token, result())
    daily = ref.collection("usage").document(periods(now)[0][0])
    assert daily.get().to_dict()["reservationCount"] == 0
    assert daily.get().to_dict()["successCount"] == 0

    next_id = str(uuid4())
    next_claim = store.claim(next_id, body)
    completed = store.finish(next_id, next_claim.token, result("rule"))
    assert not completed.usageCharged
    assert daily.get().to_dict()["successCount"] == 0
    assert daily.get().to_dict()["reservationCount"] == 0


def test_feedback_create_update_and_replay(local_firebase):
    client, user_ref, user, _, fs_url = local_firebase
    store = CoachingStore(user_ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    advice_id = str(uuid4())
    other_advice_id = str(uuid4())
    now = datetime.now(UTC)
    for item in (advice_id, other_advice_id):
        user_ref.collection("aiCoaching").document(item).set(
            {"status": "completed", "createdAt": now}
        )
    feedback_ref = user_ref.collection("aiFeedback").document(advice_id)
    first_key = str(uuid4())
    first_headers = headers(user, first_key)
    original = {"adviceId": advice_id, "rating": "helpful", "comment": "  Cafe\u0301  "}

    reply = client.post("/v1/agent/feedback", headers=first_headers, json=original)
    assert reply.status_code == 200, reply.text
    assert reply.json() == {
        "requestId": first_key,
        "feedbackId": advice_id,
        "adviceId": advice_id,
        "result": "created",
        "saved": True,
    }
    first = feedback_ref.get().to_dict()
    assert first["uid"] == user_ref.id
    assert first["comment"] == "Café"
    assert first["createdAt"] == first["updatedAt"]
    assert first["retentionExpiresAt"] - first["updatedAt"] == timedelta(days=90)

    replay = client.post(
        "/v1/agent/feedback", headers=first_headers, json={**original, "comment": "Café"}
    )
    assert replay.json() == reply.json()
    assert feedback_ref.get().to_dict() == first
    for changed in (
        {**original, "rating": "not_helpful"},
        {**original, "adviceId": other_advice_id},
    ):
        conflict = client.post("/v1/agent/feedback", headers=first_headers, json=changed)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    new_key = str(uuid4())
    update = client.post(
        "/v1/agent/feedback",
        headers=headers(user, new_key),
        json={"adviceId": advice_id, "rating": "not_helpful"},
    )
    assert update.status_code == 200
    assert update.json()["result"] == "updated"
    latest = feedback_ref.get().to_dict()
    assert latest["createdAt"] == first["createdAt"]
    assert latest["updatedAt"] >= first["updatedAt"]
    assert latest["rating"] == "not_helpful"
    assert "comment" not in latest
    assert latest["lastRequestId"] == new_key
    assert latest["lastResult"] == "updated"
    assert latest["lastRequestHash"] != first["lastRequestHash"]

    late_replay = client.post("/v1/agent/feedback", headers=first_headers, json=original)
    assert late_replay.json() == reply.json()
    assert feedback_ref.get().to_dict() == latest
    assert not list(user_ref.collection("usage").stream())
    feedback_url = f"{fs_url}/users/{user_ref.id}/aiFeedback/{advice_id}"
    assert httpx.get(feedback_url, headers=first_headers).status_code == 200
    assert httpx.delete(feedback_url, headers=first_headers).status_code == 403

    deleted = client.delete(f"/v1/agent/advice/{advice_id}", headers=headers(user))
    assert deleted.status_code == 204
    assert not feedback_ref.get().exists
    after_delete = client.post("/v1/agent/feedback", headers=first_headers, json=original)
    assert after_delete.status_code == 404
    assert after_delete.json()["error"]["code"] == "ADVICE_NOT_FOUND"


def test_feedback_requires_current_consent_and_owned_completed_advice(local_firebase):
    client, user_ref, user, other, _ = local_firebase
    advice_id = str(uuid4())
    body = {"adviceId": advice_id, "rating": "helpful"}
    target = user_ref.collection("aiCoaching").document(advice_id)
    store = CoachingStore(user_ref.id)
    grant = ConsentRequest(status="granted", policyVersion="1.0")
    target.set({"status": "completed"})

    unauthenticated = client.post(
        "/v1/agent/feedback", headers={"X-Request-Id": str(uuid4())}, json=body
    )
    assert unauthenticated.status_code == 401
    not_consented = client.post("/v1/agent/feedback", headers=headers(user), json=body)
    assert not_consented.status_code == 403
    assert not_consented.json()["error"]["code"] == "CONSENT_REQUIRED"

    store.set_consent(str(uuid4()), grant)
    CoachingStore(other["localId"]).set_consent(str(uuid4()), grant)
    not_owned = client.post("/v1/agent/feedback", headers=headers(other), json=body)
    assert not_owned.status_code == 404
    assert not_owned.json()["error"]["code"] == "ADVICE_NOT_FOUND"

    for status in ("processing", "failed", "cancelled"):
        target.update({"status": status})
        incomplete = client.post("/v1/agent/feedback", headers=headers(user), json=body)
        assert incomplete.status_code == 409
        assert incomplete.json()["error"]["code"] == "ADVICE_NOT_COMPLETED"

    target.update({"status": "completed"})
    store.set_consent(str(uuid4()), ConsentRequest(status="revoked"))
    revoked = client.post("/v1/agent/feedback", headers=headers(user), json=body)
    assert revoked.status_code == 403
    assert revoked.json()["error"]["code"] == "CONSENT_REQUIRED"
    assert not list(user_ref.collection("aiFeedback").stream())


@pytest.mark.parametrize("legacy_operation", [False, True])
def test_feedback_replay_after_advice_recreated(local_firebase, monkeypatch, legacy_operation):
    client, ref, user, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    ref.collection("wishItems").document("sample").set(
        {"status": "waiting", "createdAt": datetime.now(UTC)}
    )

    async def generate(context):
        return result("rule")

    monkeypatch.setattr(graph, "generate", generate)
    advice_id = str(uuid4())
    advice_headers = headers(user, advice_id)
    body = {"adviceType": "coaching", "wishItemId": "sample", "userMessage": "필요할까?"}
    assert client.post("/v1/agent/advice", headers=advice_headers, json=body).status_code == 200
    feedback_headers = headers(user)
    feedback_body = {"adviceId": advice_id, "rating": "helpful"}
    assert (
        client.post("/v1/agent/feedback", headers=feedback_headers, json=feedback_body).status_code
        == 200
    )
    if legacy_operation:
        operation = ref.collection("aiOperations").document(
            f"feedback-{feedback_headers['X-Request-Id']}"
        )
        old_fields = operation.get().to_dict()
        old_fields.pop("adviceCreatedAt")
        operation.set(old_fields)
    assert client.delete(f"/v1/agent/advice/{advice_id}", headers=headers(user)).status_code == 204
    assert client.post("/v1/agent/advice", headers=advice_headers, json=body).status_code == 200
    replay = client.post("/v1/agent/feedback", headers=feedback_headers, json=feedback_body)
    assert replay.status_code == 409
    assert not ref.collection("aiFeedback").document(advice_id).get().exists
    # 새 평가가 있더라도 삭제 전 요청을 새 답변에 적용하지 않는다.
    assert (
        client.post(
            "/v1/agent/feedback",
            headers=headers(user),
            json={"adviceId": advice_id, "rating": "not_helpful"},
        ).status_code
        == 200
    )
    replay = client.post("/v1/agent/feedback", headers=feedback_headers, json=feedback_body)
    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert (
        ref.collection("aiFeedback").document(advice_id).get().to_dict()["rating"] == "not_helpful"
    )


def test_orphan_feedback_can_be_deleted(local_firebase):
    client, ref, user, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    advice_id = str(uuid4())
    advice = ref.collection("aiCoaching").document(advice_id)
    advice.set({"status": "completed", "createdAt": datetime.now(UTC)})
    assert (
        client.post(
            "/v1/agent/feedback",
            headers=headers(user),
            json={"adviceId": advice_id, "rating": "helpful"},
        ).status_code
        == 200
    )
    advice.delete()  # Firestore TTL로 답변이 먼저 제거된 상황.
    delete_headers = headers(user)
    path = f"/v1/agent/advice/{advice_id}"
    assert client.delete(path, headers=delete_headers).status_code == 204
    assert not ref.collection("aiFeedback").document(advice_id).get().exists
    assert client.delete(path, headers=delete_headers).status_code == 204
    assert client.delete(path, headers=headers(user)).status_code == 404


def test_exhausted_transaction_returns_retryable_storage_error(local_firebase, monkeypatch):
    client, ref, user, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    advice_id = str(uuid4())
    ref.collection("aiCoaching").document(advice_id).set({"status": "completed"})
    attempts = []
    commit = Transaction._commit

    def conflict(self):
        attempts.append(1)
        # 실제 ABORTED처럼 서버 잠금도 해제한다. SDK의 재시도 ID는 유지한다.
        self._client._firestore_api.rollback(
            request={
                "database": self._client._database_string,
                "transaction": self.id,
            }
        )
        raise Aborted("simulated transaction contention")

    monkeypatch.setattr(Transaction, "_commit", conflict)
    auth = headers(user)
    body = {"adviceId": advice_id, "rating": "helpful"}
    response = client.post("/v1/agent/feedback", headers=auth, json=body)
    assert len(attempts) == 3
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "STORAGE_UNAVAILABLE"
    assert response.json()["error"]["retryable"] is True
    assert not ref.collection("aiFeedback").document(advice_id).get().exists
    monkeypatch.setattr(Transaction, "_commit", commit)
    assert client.post("/v1/agent/feedback", headers=auth, json=body).status_code == 200


@pytest.mark.parametrize("advice_type", ["reflection", "insight", "question_recommendation"])
def test_p1_advice_save_replay_and_quota(local_firebase, monkeypatch, advice_type):
    client, ref, user, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    now = datetime.now(UTC)
    ref.collection("wishItems").document("sample").set(
        {
            "name": "헤드폰",
            "status": "decided",
            "decision": "skipped",
            "category": "전자기기",
            "reason": "a@example.org",
            "createdAt": now,
        }
    )
    contexts = []

    async def generate(context):
        contexts.append(context)
        return result()

    monkeypatch.setattr(graph, "generate", generate)
    body = {"adviceType": advice_type}
    if advice_type == "reflection":
        body["wishItemId"] = "sample"
    auth = headers(user)
    first = client.post("/v1/agent/advice", headers=auth, json=body)
    assert first.status_code == 200, first.text
    assert first.json()["adviceType"] == advice_type
    assert first.json()["usageCharged"] is True
    assert "a@example.org" not in str(contexts)
    assert "sample" not in contexts[0]
    assert contexts[0]["adviceType"] == advice_type
    replay = client.post("/v1/agent/advice", headers=auth, json=body)
    assert replay.json() == first.json()
    assert len(contexts) == 1
    quota = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert quota.status_code == 429
    assert quota.json()["error"]["code"] == "QUOTA_EXCEEDED"


@pytest.mark.parametrize("advice_type", ["reflection", "insight", "question_recommendation"])
def test_p1_consent_and_context_validation(local_firebase, advice_type):
    client, ref, user, other, _ = local_firebase
    store = CoachingStore(ref.id)
    body = {"adviceType": advice_type}
    if advice_type == "reflection":
        body["wishItemId"] = "sample"
    assert client.post("/v1/agent/advice", headers=headers(user), json=body).status_code == 403
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    absent = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert absent.status_code == 404
    expected = "WISH_ITEM_NOT_FOUND" if advice_type == "reflection" else "CONTEXT_NOT_FOUND"
    assert absent.json()["error"]["code"] == expected
    ref.parent.document(other["localId"]).collection("wishItems").document("sample").set(
        {"status": "decided", "createdAt": datetime.now(UTC)}
    )
    # 다른 사용자의 데이터는 맥락으로 사용하지 않는다.
    assert client.post("/v1/agent/advice", headers=headers(user), json=body).status_code == 404
    assert not list(ref.collection("aiCoaching").stream())
    assert not list(ref.collection("usage").stream())


@pytest.mark.parametrize(
    "status,age,advice_type,expected",
    [
        ("waiting", 0, "reflection", 409),
        ("waiting", 4, "reflection", 200),
        ("expired", 4, "reflection", 200),
        ("waiting", 0, "question_recommendation", 200),
        ("decided", 0, "question_recommendation", 409),
    ],
)
def test_p1_item_state_rules(local_firebase, monkeypatch, status, age, advice_type, expected):
    client, ref, user, _, _ = local_firebase
    CoachingStore(ref.id).set_consent(
        str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0")
    )
    ref.collection("wishItems").document("sample").set(
        {"status": status, "createdAt": datetime.now(UTC) - timedelta(days=age)}
    )

    async def generate(context):
        return result("rule")

    monkeypatch.setattr(graph, "generate", generate)
    response = client.post(
        "/v1/agent/advice",
        headers=headers(user),
        json={"adviceType": advice_type, "wishItemId": "sample"},
    )
    assert response.status_code == expected, response.text
    if expected == 409:
        assert response.json()["error"]["code"] == "WISH_ITEM_NOT_ACTIVE"
        assert not list(ref.collection("usage").stream())


def test_p1_history_is_bounded_and_aggregated(local_firebase):
    _, ref, _, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    now = datetime.now(UTC)
    batch = store.db.batch()
    for index in range(101):
        batch.set(
            ref.collection("wishItems").document(f"item-{index}"),
            {
                "name": "원문 이름",
                "reason": "private@example.org",
                "category": "전자기기",
                "status": "waiting" if index % 2 == 0 else "decided",
                "decision": "purchased" if index % 4 == 1 else "skipped",
                "createdAt": now - timedelta(seconds=index),
            },
        )
    batch.commit()
    claim = store.claim(str(uuid4()), AdviceRequest(adviceType="insight"))
    assert "private@example.org" not in str(claim.context)
    assert "원문 이름" not in str(claim.context)
    summary = json.loads(claim.context["reason"].split("최근 기록 집계=", 1)[1])
    assert summary == {
        "sampleSize": 100,
        "limit": 100,
        "decisions": {"purchased": 25, "skipped": 25},
        "categories": {"전자기기": 100},
        "waitingCategories": {"전자기기": 50},
        "amounts": {"purchased": 0, "skipped": 0, "waiting": 0},
        "decisionReasons": [],
    }


def test_p1_decision_amount_and_previous_question_context(local_firebase):
    _, ref, _, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    now = datetime.now(UTC)
    ref.collection("wishItems").document("sample").set(
        {
            "status": "decided",
            "decision": "skipped",
            "price": 70000,
            "createdAt": now,
            "decisionReason": "a@example.org 예산을 먼저 확인했어요.",
            "buyReasons": ["자주 사용해요"],
            "resistReasons": ["대체품이 있어요"],
        }
    )
    ref.collection("aiCoaching").document(str(uuid4())).set(
        {
            "status": "completed",
            "provider": "openai",
            "createdAt": now,
            "advice": {"questions": ["예산은 충분한가요?"]},
        }
    )
    ref.collection("aiCoaching").document(str(uuid4())).set(
        {
            "status": "completed",
            "provider": "rule",
            "createdAt": now,
            "advice": {"questions": ["규칙 응답 제외 표식"]},
        }
    )
    reflection_id = str(uuid4())
    reflection = store.claim(
        reflection_id, AdviceRequest(adviceType="reflection", wishItemId="sample")
    )
    assert "예산을 먼저 확인" in reflection.context["reason"]
    assert "대체품이 있어요" in reflection.context["reason"]
    assert "a@example.org" not in str(reflection.context)
    store.finish(reflection_id, reflection.token, result("rule"))
    insight = store.claim(str(uuid4()), AdviceRequest(adviceType="question_recommendation"))
    summary = json.loads(insight.context["reason"].split("최근 기록 집계=", 1)[1])
    assert summary["amounts"]["skipped"] == 70000
    assert summary["recentQuestions"] == ["예산은 충분한가요?"]
    assert "예산을 먼저 확인" in str(summary["decisionReasons"])


def test_delete_stream_failure_and_same_key_retry(local_firebase, monkeypatch):
    client, ref, user, _, _ = local_firebase
    batch = ref._client.batch()
    for index in range(102):
        batch.set(
            ref.collection("aiCoaching").document(str(uuid4())),
            {"status": "completed", "createdAt": datetime.now(UTC)},
        )
    batch.commit()
    original = Query.stream
    calls = []

    def unavailable(self, *args, **kwargs):
        if self._parent == ref.collection("aiCoaching"):
            calls.append(1)
            if len(calls) == 2:
                raise ServiceUnavailable("simulated page failure")
        yield from original(self, *args, **kwargs)

    monkeypatch.setattr(Query, "stream", unavailable)
    request_headers = headers(user)
    response = client.delete("/v1/agent/data", headers=request_headers)
    assert response.status_code == 207, response.text
    assert response.json()["error"]["code"] == "DELETE_PARTIAL_FAILURE"
    assert response.json()["error"]["failedCount"] == 2
    assert response.json()["error"]["failedCountExact"] is True
    assert len(list(ref.collection("aiCoaching").stream())) == 2
    monkeypatch.setattr(Query, "stream", original)
    assert client.delete("/v1/agent/data", headers=request_headers).status_code == 204
    assert not list(ref.collection("aiCoaching").stream())
    assert client.delete("/v1/agent/data", headers=request_headers).status_code == 204


def test_posts_rules_enforce_author_and_own_like(local_firebase):
    _, ref, user, other, fs_url = local_firebase
    post = ref._client.collection("posts").document(str(uuid4()))
    post.set({"uid": ref.id, "content": "original", "likedBy": [], "likesCount": 0})
    url = f"{fs_url}/posts/{post.id}"
    attack = httpx.patch(
        url + "?updateMask.fieldPaths=content",
        headers=headers(other),
        json={"fields": {"content": {"stringValue": "changed"}}},
    )
    assert attack.status_code == 403
    liked_fields = {
        "likedBy": {"arrayValue": {"values": [{"stringValue": other["localId"]}]}},
        "likesCount": {"integerValue": "1"},
    }
    liked = httpx.patch(
        url + "?updateMask.fieldPaths=likedBy&updateMask.fieldPaths=likesCount",
        headers=headers(other),
        json={"fields": liked_fields},
    )
    assert liked.status_code == 200, liked.text
    liked_fields["likesCount"]["integerValue"] = "10"
    forged = httpx.patch(
        url + "?updateMask.fieldPaths=likedBy&updateMask.fieldPaths=likesCount",
        headers=headers(other),
        json={"fields": liked_fields},
    )
    assert forged.status_code == 403
    owned = httpx.patch(
        url + "?updateMask.fieldPaths=content",
        headers=headers(user),
        json={"fields": {"content": {"stringValue": "changed"}}},
    )
    assert owned.status_code == 200


def test_account_cleanup_failure_retry_and_token_rejection(local_firebase, monkeypatch):
    client, ref, user, other, _ = local_firebase
    db = ref._client
    monkeypatch.setattr(account_cleanup, "firestore_client", lambda: db)
    uid = ref.id
    ref.set({"nickname": "tester"})
    for collection in (
        "aiCoaching",
        "aiFeedback",
        "usage",
        "wishItems",
        "savingsGoals",
        "aiOperations",
    ):
        ref.collection(collection).document("sample").set({"createdAt": datetime.now(UTC)})
    owned = db.collection("posts").document(str(uuid4()))
    owned.set({"uid": uid})
    liked = db.collection("posts").document(str(uuid4()))
    liked.set({"uid": other["localId"], "likedBy": [uid, other["localId"]], "likesCount": 2})
    nickname = db.collection("nicknames").document(str(uuid4()))
    nickname.set({"uid": uid})
    actual_delete = account_cleanup.auth.delete_user

    def fail_delete(*args, **kwargs):
        raise ServiceUnavailable("simulated Auth failure")

    monkeypatch.setattr(account_cleanup.auth, "delete_user", fail_delete)
    with pytest.raises(ServiceUnavailable):
        account_cleanup.cleanup_account(uid)
    job = db.collection("accountDeletionJobs").document(uid)
    assert job.get().to_dict()["status"] == "failed"
    with pytest.raises(ApiError, match="FORBIDDEN"):
        CoachingStore(uid).set_consent(
            str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0")
        )
    assert not owned.get().exists
    assert not nickname.get().exists
    assert liked.get().to_dict()["likedBy"] == [other["localId"]]
    assert liked.get().to_dict()["likesCount"] == 1
    assert not ref.get().exists
    assert not list(ref.collection("usage").stream())
    denied = client.patch(
        "/v1/agent/consent",
        headers=headers(user),
        json={"status": "granted", "policyVersion": "1.0"},
    )
    assert denied.status_code == 401
    monkeypatch.setattr(account_cleanup.auth, "delete_user", actual_delete)
    account_cleanup.cleanup_account(uid)
    account_cleanup.cleanup_account(uid)
    assert job.get().to_dict()["status"] == "completed"
    assert not ref.get().exists
    assert (
        client.patch(
            "/v1/agent/consent",
            headers=headers(user),
            json={"status": "granted", "policyVersion": "1.0"},
        ).status_code
        == 401
    )


def test_same_request_concurrency_rate_limit_and_retry_boundary(local_firebase, monkeypatch):
    _, ref, _, _, _ = local_firebase
    monkeypatch.setenv("AI_QUOTA_ENABLED", "false")
    get_settings.cache_clear()
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    now = datetime.now(UTC)
    ref.collection("wishItems").document("sample").set({"status": "waiting", "createdAt": now})
    body = AdviceRequest(adviceType="coaching", wishItemId="sample", userMessage="필요할까?")
    key = str(uuid4())

    def claim(_):
        try:
            return store.claim(key, body)
        except ApiError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        attempts = list(executor.map(claim, range(2)))
    assert attempts.count("REQUEST_PROCESSING") == 1
    saved = ref.collection("aiCoaching").document(key)
    for expected in (1, 2):
        saved.update({"leaseExpiresAt": now - timedelta(seconds=1)})
        store.claim(key, body)
        assert saved.get().to_dict()["attemptCount"] == expected
    saved.update({"leaseExpiresAt": now - timedelta(seconds=1)})
    with pytest.raises(ApiError, match="PROCESSING_TIMEOUT"):
        store.claim(key, body)
    assert saved.get().to_dict()["retryable"] is False
    for _ in range(7):
        store.claim(str(uuid4()), body)
    with pytest.raises(ApiError, match="RATE_LIMITED"):
        store.claim(str(uuid4()), body)


def test_maintenance_expires_items_and_releases_abandoned(local_firebase, monkeypatch):
    _, ref, _, _, _ = local_firebase
    store = CoachingStore(ref.id)
    monkeypatch.setattr(maintenance, "firestore_client", lambda: store.db)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    now = datetime.now(UTC)
    wish = ref.collection("wishItems").document("sample")
    wish.set({"status": "waiting", "createdAt": now, "expiresAt": now + timedelta(days=3)})
    key = str(uuid4())
    store.claim(
        key, AdviceRequest(adviceType="coaching", wishItemId="sample", userMessage="필요할까?")
    )
    wish.update({"expiresAt": now - timedelta(seconds=1)})
    saved = ref.collection("aiCoaching").document(key)
    saved.update({"leaseExpiresAt": now - timedelta(seconds=1)})
    maintenance.main()
    assert wish.get().to_dict()["status"] == "expired"
    assert saved.get().to_dict()["status"] == "failed"
    assert saved.get().to_dict()["errorCode"] == "PROCESSING_TIMEOUT"
    assert (
        ref.collection("usage").document(periods(now)[0][0]).get().to_dict()["reservationCount"]
        == 0
    )


def test_delete_reports_inexact_count_when_reads_and_count_fail(local_firebase, monkeypatch):
    client, ref, user, _, _ = local_firebase
    ref.collection("aiCoaching").document(str(uuid4())).set(
        {"status": "completed", "createdAt": datetime.now(UTC)}
    )
    original = Query.stream

    def unavailable(self, *args, **kwargs):
        if self._parent == ref.collection("aiCoaching"):
            raise ServiceUnavailable("simulated read failure")
        yield from original(self, *args, **kwargs)

    def count_unavailable(*args, **kwargs):
        raise ServiceUnavailable("simulated aggregation failure")

    monkeypatch.setattr(Query, "stream", unavailable)
    monkeypatch.setattr(AggregationQuery, "get", count_unavailable)
    response = client.delete("/v1/agent/data", headers=headers(user))
    assert response.status_code == 207
    assert response.json()["error"]["failedCount"] == 1
    assert response.json()["error"]["failedCountExact"] is False


@pytest.mark.parametrize(
    "boundary",
    [
        datetime(2026, 12, 22, 14, 59, 59, tzinfo=UTC),
        datetime(2026, 12, 31, 14, 59, 59, tzinfo=UTC),
    ],
)
def test_current_quota_after_day_or_month_rollover(local_firebase, monkeypatch, boundary):
    _, ref, _, _, _ = local_firebase
    clock = [boundary]

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(store_module, "datetime", FrozenDateTime)
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    ref.collection("wishItems").document("sample").set({"status": "waiting", "createdAt": boundary})
    body = AdviceRequest(adviceType="coaching", wishItemId="sample", userMessage="필요할까?")
    key = str(uuid4())
    claimed = store.claim(key, body)
    old_periods = periods(clock[0])
    clock[0] += timedelta(seconds=2)
    reply = store.finish(key, claimed.token, result())
    assert reply.usage.dailyResetAt > clock[0]
    assert reply.usage.monthlyResetAt > clock[0]
    assert reply.usage.dailyRemaining == 1
    assert reply.usage.monthlyRemaining == (10 if boundary.day == 31 else 9)
    for period_id, _, _ in old_periods:
        usage_doc = ref.collection("usage").document(period_id).get().to_dict()
        assert usage_doc["successCount"] == 1
        assert usage_doc["reservationCount"] == 0
        assert usage_doc["documentId"] == period_id
    assert store.claim(str(uuid4()), body).token


def test_rate_limited_requests_skip_history_reads(local_firebase, monkeypatch):
    _, ref, _, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    ref.collection("aiOperations").document("advice-rate").set(
        {"timestamps": [datetime.now(UTC)] * 10}
    )

    def history_read(*args, **kwargs):
        pytest.fail("빈도 제한 요청에서 이력을 조회하면 안 됩니다.")

    monkeypatch.setattr(store_module, "active_context", history_read)
    for advice_type in ("insight", "question_recommendation"):
        with pytest.raises(ApiError, match="RATE_LIMITED"):
            store.claim(str(uuid4()), AdviceRequest(adviceType=advice_type))
    assert not list(ref.collection("aiCoaching").stream())
    assert not list(ref.collection("usage").stream())


def test_deadline_cancels_generation_and_releases_usage(local_firebase, monkeypatch):
    client, ref, user, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    ref.collection("wishItems").document("sample").set(
        {"status": "waiting", "createdAt": datetime.now(UTC)}
    )
    monkeypatch.setattr("app.api.middleware.ADVICE_TIMEOUT_SECONDS", 0.3)
    cancelled = []

    async def slow(context):
        import asyncio

        try:
            await asyncio.sleep(2)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        pytest.fail("만료된 모델 작업이 끝까지 실행됐습니다.")

    monkeypatch.setattr(graph, "generate", slow)
    key = str(uuid4())
    reply = client.post(
        "/v1/agent/advice",
        headers=headers(user, key),
        json={"adviceType": "coaching", "wishItemId": "sample", "userMessage": "필요할까?"},
    )
    assert reply.status_code == 504
    assert cancelled == [True]
    saved = ref.collection("aiCoaching").document(key).get().to_dict()
    assert saved["status"] == "failed"
    assert saved["errorCode"] == "PROVIDER_TIMEOUT"
    assert saved["usageCharged"] is False
    assert (
        ref.collection("usage")
        .document(periods(datetime.now(UTC))[0][0])
        .get()
        .to_dict()["reservationCount"]
        == 0
    )


@pytest.mark.parametrize("stage", ["claim", "finish"])
@pytest.mark.parametrize("inside_transaction", [False, True])
def test_deadline_blocks_late_storage_worker(
    local_firebase, monkeypatch, stage, inside_transaction
):
    client, ref, user, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    now = datetime.now(UTC)
    ref.collection("wishItems").document("sample").set({"status": "waiting", "createdAt": now})
    monkeypatch.setattr("app.api.middleware.ADVICE_TIMEOUT_SECONDS", 0.3)
    finished = Event()
    original = getattr(CoachingStore, stage)

    if inside_transaction:
        target = store_module if stage == "claim" else store_module.usage
        method = "active_context" if stage == "claim" else "settle"
        original_step = getattr(target, method)

        def delayed_step(*args, **kwargs):
            value = original_step(*args, **kwargs)
            time.sleep(0.5)
            return value

        monkeypatch.setattr(target, method, delayed_step)

    def delayed(self, *args):
        try:
            if not inside_transaction:
                time.sleep(0.5)
            return original(self, *args)
        finally:
            finished.set()

    async def generate(context):
        return result()

    monkeypatch.setattr(CoachingStore, stage, delayed)
    monkeypatch.setattr(graph, "generate", generate)
    key = str(uuid4())
    reply = client.post(
        "/v1/agent/advice",
        headers=headers(user, key),
        json={"adviceType": "coaching", "wishItemId": "sample", "userMessage": "필요할까?"},
    )
    assert reply.status_code == 504
    assert finished.wait(5)
    saved = ref.collection("aiCoaching").document(key).get().to_dict()
    if stage == "claim":
        assert saved is None
        assert not list(ref.collection("usage").stream())
    else:
        assert saved["status"] == "failed"
        assert "advice" not in saved
        assert (
            ref.collection("usage").document(periods(now)[0][0]).get().to_dict()["reservationCount"]
            == 0
        )


def test_usage_document_id_is_added_to_legacy_usage_on_settle(local_firebase):
    _, ref, _, _, _ = local_firebase
    store = CoachingStore(ref.id)
    store.set_consent(str(uuid4()), ConsentRequest(status="granted", policyVersion="1.0"))
    now = datetime.now(UTC)
    ref.collection("wishItems").document("sample").set({"status": "waiting", "createdAt": now})
    key = str(uuid4())
    claimed = store.claim(
        key, AdviceRequest(adviceType="coaching", wishItemId="sample", userMessage="필요할까?")
    )
    for period_id, _, _ in periods(now):
        document = ref.collection("usage").document(period_id)
        data = document.get().to_dict()
        data.pop("documentId")
        document.set(data)
    store.finish(key, claimed.token, result("rule"))
    for period_id, _, _ in periods(now):
        assert (
            ref.collection("usage").document(period_id).get().to_dict()["documentId"] == period_id
        )
