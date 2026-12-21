"""로컬 Firebase Emulator에서 API, Firestore 트랜잭션, 보안 규칙을 함께 검증한다."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client

from app.coaching.agents import graph
from app.coaching.contracts import Advice, AdviceRequest, ConsentRequest
from app.coaching.store import CoachingStore
from app.coaching.usage import periods
from app.core.config import get_settings
from app.core.errors import ApiError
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
