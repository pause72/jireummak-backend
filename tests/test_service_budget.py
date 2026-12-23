"""서버 공용 예산: 원자적 사전 차단, 모든 제공자·사용자·실패 경로와 Rules 검증."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from google.api_core.exceptions import ServiceUnavailable
from pydantic import ValidationError
from test_firestore_emulator import headers, result
from test_firestore_emulator import local_firebase as local_firebase

from app.coaching import budget
from app.coaching.agents import graph, runtime
from app.coaching.usage import periods
from app.core.config import ProviderPrice, Settings


@pytest.mark.parametrize("amount", [0, -1, float("nan"), float("inf")])
def test_monthly_budget_rejects_nonpositive_or_nonfinite_limit(amount):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ai_service_monthly_budget_usd=amount)


def test_service_budget_is_enabled_by_default():
    assert (
        Settings(_env_file=None, ai_service_budget_enabled=True).ai_service_monthly_budget_usd == 20
    )
    # conftest는 테스트 격리를 위해 env 값을 false로 둔다. 클래스의 배포 기본값은 true다.
    assert Settings.model_fields["ai_service_budget_enabled"].default is True


def test_allowance_counts_schema_utf8_output_and_rounds_up():
    settings = Settings(
        _env_file=None,
        ai_max_output_tokens=700,
        ai_provider_prices={
            "openai:mock": ProviderPrice(input_per_million=1, output_per_million=2)
        },
    )
    small = budget.call_allowance(settings, "openai", "mock", {"messages": ["가"]})
    large = budget.call_allowance(settings, "openai", "mock", {"messages": ["가" * 100]})
    assert large - small == 297  # 추가 UTF-8 99자 × 3바이트 × $1/백만 토큰
    assert small > budget.INPUT_TOKEN_MARGIN + 1400
    assert budget.micros(0.0000001) == 1
    assert budget.limit_micros(0.0000015) == 1


@pytest.mark.parametrize("prices", [{}, {"openai:mock": ProviderPrice()}])
def test_missing_or_zero_price_fails_closed(prices):
    settings = Settings(_env_file=None, ai_provider_prices=prices)
    with pytest.raises(runtime.ProviderUnavailable, match="budget_price_missing"):
        budget.call_allowance(settings, "openai", "mock", {})


def test_jev_requires_flat_call_price():
    settings = Settings(
        _env_file=None,
        ai_provider_prices={"jev:mock": ProviderPrice(input_per_million=1)},
    )
    with pytest.raises(runtime.ProviderUnavailable, match="budget_jev_flat_price_required"):
        budget.call_allowance(settings, "jev", "mock", {})


@pytest.fixture
def service_budget(local_firebase, monkeypatch):
    client, ref, user, other, base = local_firebase
    db = ref._client
    # local_firebase는 로컬 demo 프로젝트 연결을 확인한 경우에만 실행된다.
    for snapshot in db.collection("aiServiceBudgets").stream():
        snapshot.reference.delete()
    settings = Settings(
        _env_file=None,
        ai_service_budget_enabled=True,
        ai_service_monthly_budget_usd=1,
        openai_api_key="fake-key",
        openai_model="mock-openai",
        anthropic_api_key="fake-key",
        anthropic_model="mock-claude",
        jev_api_key="fake-key",
        jev_model="mock-jev",
        ai_provider_prices={
            "jev:mock-jev": ProviderPrice(per_call_usd=0.01),
            "openai:mock-openai": ProviderPrice(per_call_usd=0.10),
            "claude:mock-claude": ProviderPrice(per_call_usd=0.20),
        },
    )
    for module in (budget, graph, runtime):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    monkeypatch.setattr(budget, "firestore_client", lambda: db)
    monkeypatch.setattr(runtime, "breaker", runtime.CircuitBreaker())
    observed = {"calls": [], "openai_failure": None}

    class FakeOpenAI:
        def __init__(self, **kwargs):
            pass

        def with_structured_output(self, *args, **kwargs):
            return self

        async def ainvoke(self, messages):
            observed["calls"].append("openai")
            if observed["openai_failure"]:
                raise observed["openai_failure"]
            return {
                "parsed": result().advice,
                "raw": SimpleNamespace(usage_metadata={"input_tokens": 10, "output_tokens": 5}),
            }

    original = httpx.AsyncClient

    def reply(request):
        if request.url.host == "thejevai.com":
            observed["calls"].append("jev")
            return httpx.Response(
                200,
                json={
                    "data": {
                        "result": {
                            "answers": {
                                "agent": {"choice": "reflection", "confidence": 0.9},
                                "needs_context": {"noul": 0.2},
                            }
                        }
                    }
                },
            )
        assert request.url.host == "api.anthropic.com"
        observed["calls"].append("claude")
        return httpx.Response(
            200,
            json={
                "content": [{"name": "submit_advice", "input": result().advice.model_dump()}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )

    monkeypatch.setattr(graph, "ChatOpenAI", FakeOpenAI)
    monkeypatch.setattr(
        graph.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(reply), trust_env=False),
    )
    yield local_firebase, settings, observed, db
    for snapshot in db.collection("aiServiceBudgets").stream():
        snapshot.reference.delete()


def prepare(client, ref, user, *, task="reflection"):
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
            "status": "waiting" if task == "coaching" else "decided",
            "createdAt": datetime.now(UTC),
            "name": "헤드폰",
        }
    )
    return {"adviceType": task, "wishItemId": "sample", "userMessage": "필요할까요?"}


def ledger(db):
    return db.collection("aiServiceBudgets").document(periods(datetime.now(UTC))[1][0])


def test_global_cap_is_shared_across_users_and_completed_replay_is_free(service_budget):
    (client, ref, user, other, _), settings, observed, db = service_budget
    settings.ai_service_monthly_budget_usd = 0.10
    body = prepare(client, ref, user)
    auth = headers(user)
    first = client.post("/v1/agent/advice", headers=auth, json=body)
    assert first.status_code == 200 and first.json()["provider"] == "openai"
    replay = client.post("/v1/agent/advice", headers=auth, json=body)
    assert replay.json() == first.json()
    other_ref = db.collection("users").document(other["localId"])
    prepare(client, other_ref, other)
    blocked = client.post("/v1/agent/advice", headers=headers(other), json=body)
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["provider"] == "rule"
    assert blocked.json()["usageCharged"] is False
    assert observed["calls"] == ["openai"]
    data = ledger(db).get().to_dict()
    assert data["allocatedMicros"] == data["limitMicros"] == 100000
    assert data["callCount"] == 1
    assert "userMessage" not in data and "uid" not in data
    saved = other_ref.collection("aiCoaching").document(blocked.json()["adviceId"]).get().to_dict()
    assert all(call["budgetDeniedReason"] == "budget_exhausted" for call in saved["providerCalls"])
    for entry in other_ref.collection("usage").stream():
        assert entry.to_dict()["successCount"] == entry.to_dict()["reservationCount"] == 0


def test_budget_transaction_prevents_concurrent_overallocation(service_budget):
    _, _, _, db = service_budget

    def attempt():
        try:
            budget.ServiceBudget().consume(100000, 100000)
            return True
        except runtime.ProviderUnavailable:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: attempt(), range(2)))
    assert sorted(outcomes) == [False, True]
    assert ledger(db).get().to_dict()["allocatedMicros"] == 100000
    assert ledger(db).get().to_dict()["callCount"] == 1


def test_budget_counts_jev_and_failed_openai_and_claude_fallback(service_budget):
    (client, ref, user, _, _), settings, observed, db = service_budget
    settings.ai_service_monthly_budget_usd = 0.31
    observed["openai_failure"] = TimeoutError()
    body = prepare(client, ref, user, task="coaching")
    response = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert response.status_code == 200, response.text
    assert response.json()["provider"] == "claude"
    assert response.json()["usageCharged"] is True
    assert "openai_timeout" in response.json()["fallbackReasons"]
    assert observed["calls"] == ["jev", "openai", "claude"]
    data = ledger(db).get().to_dict()
    assert data["allocatedMicros"] == 310000 and data["callCount"] == 3


def test_jev_consuming_last_budget_prevents_both_generation_calls(service_budget):
    (client, ref, user, _, _), settings, observed, db = service_budget
    settings.ai_service_monthly_budget_usd = 0.01
    body = prepare(client, ref, user, task="coaching")
    response = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert response.status_code == 200, response.text
    assert response.json()["provider"] == "rule"
    assert response.json()["routingFallbackUsed"] is False
    assert response.json()["usageCharged"] is False
    assert observed["calls"] == ["jev"]
    assert ledger(db).get().to_dict()["allocatedMicros"] == 10000


@pytest.mark.parametrize("cause", ["missing_price", "storage_unavailable"])
def test_unaccountable_calls_are_skipped_without_charging_user(service_budget, monkeypatch, cause):
    (client, ref, user, _, _), settings, observed, db = service_budget
    if cause == "missing_price":
        settings.ai_provider_prices = {}
    else:

        def unavailable(*args):
            raise ServiceUnavailable("simulated budget ledger outage")

        monkeypatch.setattr(budget.ServiceBudget, "consume", unavailable)
    body = prepare(client, ref, user)
    response = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert response.status_code == 200, response.text
    assert response.json()["provider"] == "rule"
    assert response.json()["usageCharged"] is False
    assert observed["calls"] == []
    assert not ledger(db).get().exists


def test_month_rollover_uses_seoul_period_and_does_not_refund_unfinished_calls(
    service_budget, monkeypatch
):
    _, _, _, db = service_budget

    class Clock(datetime):
        now_value = datetime(2026, 12, 31, 14, 59, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.now_value

    monkeypatch.setattr(budget, "datetime", Clock)
    assert budget.ServiceBudget().consume(100000, 100000) == "2026-12"
    # 응답·정산이 없었던 호출도 이미 배정한 예산을 재사용하지 않는다.
    with pytest.raises(runtime.ProviderUnavailable, match="budget_exhausted"):
        budget.ServiceBudget().consume(1, 100000)
    Clock.now_value = datetime(2026, 12, 31, 15, 1, tzinfo=UTC)
    assert budget.ServiceBudget().consume(100000, 100000) == "2027-01"
    assert (
        db.collection("aiServiceBudgets").document("2026-12").get().to_dict()["allocatedMicros"]
        == 100000
    )
    january = db.collection("aiServiceBudgets").document("2027-01").get().to_dict()
    assert january["allocatedMicros"] == 100000
    assert january["resetAt"] == datetime(2027, 1, 31, 15, tzinfo=UTC)


def test_budget_ledger_is_server_only_and_is_not_removed_by_user_ai_deletion(service_budget):
    (client, ref, user, other, base), _, _, db = service_budget
    body = prepare(client, ref, user)
    assert client.post("/v1/agent/advice", headers=headers(user), json=body).status_code == 200
    url = f"{base}/aiServiceBudgets/{ledger(db).id}"
    for account in (user, other):
        assert httpx.get(url, headers=headers(account)).status_code == 403
        assert httpx.patch(url, headers=headers(account), json={"fields": {}}).status_code == 403
        assert httpx.delete(url, headers=headers(account)).status_code == 403
    assert httpx.get(f"{base}/aiServiceBudgets", headers=headers(user)).status_code == 403
    assert client.delete("/v1/agent/data", headers=headers(user)).status_code == 204
    assert ledger(db).get().to_dict()["allocatedMicros"] == 100000


def test_explicitly_disabled_budget_preserves_provider_behavior(service_budget):
    (client, ref, user, _, _), settings, observed, db = service_budget
    settings.ai_service_budget_enabled = False
    settings.ai_provider_prices = {}
    body = prepare(client, ref, user)
    response = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert response.status_code == 200 and response.json()["provider"] == "openai"
    assert observed["calls"] == ["openai"]
    assert not ledger(db).get().exists


def test_deadline_stops_late_budget_commit_and_provider_work(service_budget, monkeypatch):
    import time

    (client, ref, user, _, _), _, observed, db = service_budget
    body = prepare(client, ref, user)
    original = budget.ServiceBudget.consume
    finished = Event()

    def slow(self, *args):
        try:
            time.sleep(0.5)
            return original(self, *args)
        finally:
            finished.set()

    monkeypatch.setattr(budget.ServiceBudget, "consume", slow)
    monkeypatch.setattr("app.api.middleware.ADVICE_TIMEOUT_SECONDS", 0.3)
    response = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert response.status_code == 504
    assert finished.wait(3)
    assert observed["calls"] == []
    assert not ledger(db).get().exists
    for entry in ref.collection("usage").stream():
        assert entry.to_dict()["reservationCount"] == 0
