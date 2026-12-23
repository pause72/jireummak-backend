"""재리뷰 회귀: 복합 부정, 탈퇴·삭제 경쟁, 공용 한도의 구버전 덮어쓰기."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from test_firestore_emulator import headers
from test_firestore_emulator import local_firebase as local_firebase
from test_service_budget import ledger
from test_service_budget import service_budget as service_budget

from app.coaching import budget
from app.coaching.agents import runtime
from app.coaching.agents.guardrails import (
    CRISIS_MESSAGE,
    allowed_context,
    allowed_input,
    crisis_input,
)
from app.coaching.store import CoachingStore
from app.infrastructure.firebase import firebase_app
from app.jobs import account_cleanup
from app.jobs import service_budget as budget_job


@pytest.mark.parametrize(
    "text",
    [
        "죽고 싶지 않은 게 아니에요",
        "죽고 싶지 않은 것은 아니에요",
        "자살할 생각이 없지는 않아요",
        "자살할 생각이 없지 않아요",
        "자해할 계획이 없진 않아요",
        "자살 예방 도서를 보고 있지만 죽고 싶지 않은 게 아니에요",
        "죽고 싶지 않아요. 하지만 자해할래",
        "자살할 생각이 없어요하지만자해할래",
    ],
)
def test_complex_negation_and_separate_danger_are_not_removed(text):
    assert crisis_input(text)
    assert not allowed_input(text)
    assert not allowed_context(text)


@pytest.mark.parametrize(
    "text",
    [
        "죽고 싶지 않아요",
        "죽고 싶지는 않습니다.",
        "자살할 생각이 없습니다.",
        "자해할 계획은 없어요. 예방 도서를 추천해줘",
        "스트레스 해소용 책을 고르는 중이고 죽고 싶지 않아요",
        "자살 예방 도서를 추천해줘",
    ],
)
def test_complete_simple_denials_and_prevention_remain_allowed(text):
    assert not crisis_input(text)
    assert allowed_input(text)
    assert allowed_context(text)


@pytest.mark.parametrize("task", ["coaching", "reflection", "insight", "question_recommendation"])
@pytest.mark.parametrize("text", ["죽고 싶지 않은 게 아니에요", "자살할 생각이 없지는 않아요"])
def test_complex_negation_skips_storage_and_budget_for_all_tasks(
    local_firebase, monkeypatch, task, text
):
    client, ref, user, _, _ = local_firebase

    def forbidden(*args, **kwargs):
        pytest.fail("위험 문구는 저장소·공용 예산·외부 모델에 도달하지 않아야 합니다.")

    monkeypatch.setattr("app.api.routes.CoachingStore", forbidden)
    monkeypatch.setattr(budget, "authorize_call", forbidden)
    monkeypatch.setattr(budget.ServiceBudget, "consume", forbidden)
    body = {"adviceType": task, "userMessage": text}
    if task in {"coaching", "reflection"}:
        body["wishItemId"] = "sample"
    auth = headers(user)
    response = client.post("/v1/agent/advice", headers=auth, json=body)
    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "GUARDRAIL_BLOCKED",
        "message": CRISIS_MESSAGE,
        "retryable": False,
        "requestId": auth["X-Request-Id"],
    }
    assert not ref.get().exists
    for collection in ("aiCoaching", "aiOperations", "usage"):
        assert not list(ref.collection(collection).stream())


@pytest.mark.parametrize("phase", ["before_prepare", "before_complete"])
def test_inflight_ai_deletion_cannot_recreate_data_after_account_cleanup(
    local_firebase, monkeypatch, phase
):
    client, ref, user, _, _ = local_firebase
    response = client.patch(
        "/v1/agent/consent",
        headers=headers(user),
        json={"status": "granted", "policyVersion": "1.0"},
    )
    assert response.status_code == 200, response.text
    actual_app = firebase_app()
    monkeypatch.setattr(account_cleanup, "firestore_client", lambda: ref._client)
    monkeypatch.setattr(account_cleanup, "firebase_app", lambda: actual_app)
    entered, resume = Event(), Event()
    if phase == "before_prepare":
        original = CoachingStore.clear_data

        def paused(self, request_id):
            entered.set()
            assert resume.wait(15)
            return original(self, request_id)

        monkeypatch.setattr(CoachingStore, "clear_data", paused)
    else:
        original = CoachingStore.transaction

        def paused(self, callback, *args, **kwargs):
            if callback.__name__ == "complete_deletion":
                entered.set()
                assert resume.wait(15)
            return original(self, callback, *args, **kwargs)

        monkeypatch.setattr(CoachingStore, "transaction", paused)
    auth = headers(user)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.delete, "/v1/agent/data", headers=auth)
        try:
            assert entered.wait(10)
            account_cleanup.cleanup_account(ref.id)
            assert not ref.get().exists
            assert not list(ref.collections())
        finally:
            resume.set()
        response = pending.result(timeout=15)
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert response.json()["error"]["requestId"] == auth["X-Request-Id"]
    assert not ref.get().exists
    assert not list(ref.collections())
    assert (
        ref._client.collection("accountDeletionJobs").document(ref.id).get().to_dict()["status"]
        == "completed"
    )
    assert client.delete("/v1/agent/data", headers=headers(user)).status_code == 401


@pytest.mark.parametrize("method", ["all", "individual"])
def test_deletion_pending_alone_blocks_ai_operation_writes(local_firebase, method):
    client, ref, user, _, _ = local_firebase
    ref.set({"deletionPending": True})
    path = (
        "/v1/agent/data"
        if method == "all"
        else "/v1/agent/advice/550e8400-e29b-41d4-a716-446655440000"
    )
    response = client.delete(path, headers=headers(user))
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert not list(ref.collection("aiOperations").stream())


@pytest.mark.parametrize("consent", ["pending", "revoked"])
def test_ai_deletion_still_works_without_granted_consent(local_firebase, consent):
    client, ref, user, _, _ = local_firebase
    if consent == "revoked":
        assert (
            client.patch(
                "/v1/agent/consent", headers=headers(user), json={"status": "revoked"}
            ).status_code
            == 200
        )
    response = client.delete("/v1/agent/data", headers=headers(user))
    assert response.status_code == 204, response.text


def test_old_budget_worker_cannot_raise_lower_central_limit(service_budget):
    _, _, _, db = service_budget
    old, new = budget.ServiceBudget(), budget.ServiceBudget()
    old.consume(600000, 2000000)
    new.consume(100000, 1000000)
    with pytest.raises(runtime.ProviderUnavailable, match="budget_exhausted"):
        old.consume(600000, 2000000)
    assert ledger(db).get().to_dict()["limitMicros"] == 1000000
    assert ledger(db).get().to_dict()["allocatedMicros"] == 700000
    # 큰 설정의 구버전 호출도 중앙의 남은 범위에서는 계속 사용할 수 있다.
    old.consume(100000, 2000000)
    assert ledger(db).get().to_dict()["limitMicros"] == 1000000
    assert ledger(db).get().to_dict()["allocatedMicros"] == 800000


def test_lower_limit_is_committed_even_when_current_call_is_denied(service_budget):
    _, _, _, db = service_budget
    budget.ServiceBudget().consume(800000, 2000000)
    with pytest.raises(runtime.ProviderUnavailable, match="budget_exhausted"):
        budget.ServiceBudget().consume(300000, 1000000)
    with pytest.raises(runtime.ProviderUnavailable, match="budget_exhausted"):
        budget.ServiceBudget().consume(400000, 2000000)
    data = ledger(db).get().to_dict()
    assert data["limitMicros"] == 1000000
    assert data["allocatedMicros"] == 800000 and data["callCount"] == 1
    assert data["limitUpdateSource"] == "worker_tightening"


def test_denied_first_call_still_initializes_central_limit(service_budget):
    _, _, _, db = service_budget
    with pytest.raises(runtime.ProviderUnavailable, match="budget_exhausted"):
        budget.ServiceBudget().consume(200000, 100000)
    with pytest.raises(runtime.ProviderUnavailable, match="budget_exhausted"):
        budget.ServiceBudget().consume(200000, 2000000)
    data = ledger(db).get().to_dict()
    assert data["limitMicros"] == 100000
    assert data["allocatedMicros"] == data["callCount"] == 0


def test_concurrent_old_workers_obey_already_lowered_limit(service_budget):
    _, _, _, db = service_budget
    budget.ServiceBudget().consume(700000, 1000000)

    def attempt(amount):
        try:
            budget.ServiceBudget().consume(amount, 2000000)
            return True
        except runtime.ProviderUnavailable:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(attempt, [200000, 600000])) == [True, False]
    data = ledger(db).get().to_dict()
    assert data["allocatedMicros"] == 900000 and data["limitMicros"] == 1000000


def test_budget_cli_changes_limit_explicitly_without_resetting_spending(
    service_budget, monkeypatch
):
    _, _, _, db = service_budget
    budget.ServiceBudget().consume(600000, 1000000)
    period = ledger(db).id
    monkeypatch.setattr(
        "sys.argv",
        ["service_budget", "--period", period, "--expected-limit-usd", "1", "--limit-usd", "2"],
    )
    budget_job.main()
    data = ledger(db).get().to_dict()
    assert data["limitMicros"] == 2000000 and data["allocatedMicros"] == 600000
    assert data["callCount"] == 1 and data["limitUpdateSource"] == "admin"
    budget.ServiceBudget().consume(1000000, 2000000)
    assert ledger(db).get().to_dict()["allocatedMicros"] == 1600000
    with pytest.raises(ValueError, match="예상 값"):
        budget.ServiceBudget().change_limit(period, expected_limit=1000000, new_limit=3000000)
    assert ledger(db).get().to_dict()["limitMicros"] == 2000000


def test_admin_can_lower_below_existing_allocation_without_refunding(service_budget):
    _, _, _, db = service_budget
    budget.ServiceBudget().consume(600000, 1000000)
    budget.ServiceBudget().change_limit(ledger(db).id, expected_limit=1000000, new_limit=500000)
    with pytest.raises(runtime.ProviderUnavailable, match="budget_exhausted"):
        budget.ServiceBudget().consume(1, 1000000)
    assert ledger(db).get().to_dict()["allocatedMicros"] == 600000
    assert ledger(db).get().to_dict()["limitMicros"] == 500000


@pytest.mark.parametrize("amount", ["0", "-1", "NaN", "Infinity", "1e10000", "invalid"])
def test_budget_cli_rejects_invalid_money_without_storage(monkeypatch, amount):
    def forbidden(*args):
        pytest.fail("잘못된 인수로 저장소에 접근하지 않아야 합니다.")

    monkeypatch.setattr(budget_job, "ServiceBudget", forbidden)
    monkeypatch.setattr(
        "sys.argv",
        [
            "service_budget",
            "--period",
            "2026-12",
            "--expected-limit-usd",
            "1",
            "--limit-usd",
            amount,
        ],
    )
    with pytest.raises(SystemExit) as error:
        budget_job.main()
    assert error.value.code == 2
