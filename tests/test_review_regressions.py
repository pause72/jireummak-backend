"""리뷰 6건을 실제 클라이언트 쓰기와 서버 API까지 연결해 검증한다."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.cloud.firestore_v1.base_query import FieldFilter
from google.cloud.firestore_v1.transaction import Transaction
from test_firestore_emulator import headers, result
from test_firestore_emulator import local_firebase as local_firebase
from test_rules import register_nickname, wish, write

from app.coaching.agents import graph
from app.coaching.items import won_amount
from app.core.errors import ApiError
from app.profiles.nicknames import NicknameRequest, NicknameStore


def grant(client, user):
    response = client.patch(
        "/v1/agent/consent",
        headers=headers(user),
        json={"status": "granted", "policyVersion": "1.0"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def capture_context(monkeypatch):
    captured = []

    async def generate(context):
        captured.append(context)
        return result("rule")

    monkeypatch.setattr(graph, "generate", generate)
    return captured


def advice(client, user, **body):
    response = client.post("/v1/agent/advice", headers=headers(user), json=body)
    assert response.status_code == 200, response.text
    return response


@pytest.mark.parametrize(
    "status,outcome", [("purchased", "purchased"), ("cancelled", "skipped"), ("passed", None)]
)
def test_legacy_rules_to_reflection_and_insight(local_firebase, monkeypatch, status, outcome):
    client, ref, user, _, base = local_firebase
    grant(client, user)
    captured = capture_context(monkeypatch)
    url = f"{base}/users/{ref.id}/wishItems/legacy"
    now = datetime.now(UTC)
    data = {
        "name": "기존 앱 항목",
        "price": 849000.0,
        "reason": None,
        "createdAt": now,
        "status": "waiting",
    }
    assert write(url, user, data).status_code == 200
    changes = {"status": status, "decidedAt": datetime.now(UTC)}
    assert write(url, user, changes, changes).status_code == 200
    advice(client, user, adviceType="reflection", wishItemId="legacy")
    assert f"결정 결과={outcome or 'undecided'}" in captured[-1]["reason"]
    assert captured[-1]["price"] == 849000
    assert type(captured[-1]["price"]) is int
    advice(client, user, adviceType="insight")
    summary = json.loads(captured[-1]["reason"].split("최근 기록 집계=", 1)[1])
    assert summary["decisions"] == ({outcome: 1} if outcome else {})
    assert summary["amounts"]["purchased"] == (849000 if outcome == "purchased" else 0)
    assert summary["amounts"]["skipped"] == (849000 if outcome == "skipped" else 0)
    assert ref.collection("wishItems").document("legacy").get().to_dict()["status"] == status


@pytest.mark.parametrize("decision", [None, "purchased", "skipped"])
def test_integral_double_amounts_in_new_schema(local_firebase, monkeypatch, decision):
    client, ref, user, _, base = local_firebase
    grant(client, user)
    captured = capture_context(monkeypatch)
    url = f"{base}/users/{ref.id}/wishItems/modern"
    data = {**wish(datetime.now(UTC)), "price": 12345.0}
    assert write(url, user, data).status_code == 200
    if decision:
        changes = {
            "status": "decided",
            "decision": decision,
            "decidedAt": datetime.now(UTC),
            "updatedAt": datetime.now(UTC),
        }
        assert write(url, user, changes, changes).status_code == 200
    advice(client, user, adviceType="question_recommendation")
    summary = json.loads(captured[-1]["reason"].split("최근 기록 집계=", 1)[1])
    assert summary["amounts"] == {
        key: 12345 if key == (decision or "waiting") else 0
        for key in ("purchased", "skipped", "waiting")
    }


@pytest.mark.parametrize(
    "value", [True, False, -1, 1.5, float("nan"), float("inf"), 10**12 + 1, "1", None]
)
def test_invalid_historical_amounts_are_not_used(value):
    assert won_amount(value) is None


@pytest.mark.parametrize("value,expected", [(0, 0), (0.0, 0), (849000.0, 849000), (10**12, 10**12)])
def test_won_amount_keeps_valid_integer_values(value, expected):
    assert won_amount(value) == expected
    assert type(won_amount(value)) is int


def test_nickname_api_normalization_replay_rename_and_conflict(local_firebase):
    client, ref, user, other, _ = local_firebase
    key = str(uuid4())
    auth = headers(user, key)
    route = "/v1/users/me/nickname"
    first = client.patch(route, headers=auth, json={"nickname": "  e\u0301  "})
    assert first.status_code == 200, first.text
    assert first.json()["nickname"] == "é"
    assert client.patch(route, headers=auth, json={"nickname": "é"}).json() == first.json()
    assert client.patch(route, headers=auth, json={"nickname": "다른이름"}).status_code == 409
    index = ref._client.collection("nicknames")
    assert index.document("é").get().to_dict() == {"documentId": "é", "uid": ref.id}
    index.document("이미사용중").set({"uid": other["localId"]})
    conflict = client.patch(route, headers=headers(user), json={"nickname": "이미사용중"})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "NICKNAME_TAKEN"
    assert index.document("é").get().exists
    assert ref.get().to_dict()["nickname"] == "é"

    post = ref._client.collection("posts").document(str(uuid4()))
    post.set({"uid": ref.id, "nickname": "é"})
    changed = client.patch(route, headers=headers(user), json={"nickname": "새이름"})
    assert changed.status_code == 200
    assert not index.document("é").get().exists
    assert index.document("새이름").get().to_dict()["uid"] == ref.id
    profile = ref.get().to_dict()
    assert profile["documentId"] == ref.id
    assert profile["nickname"] == "새이름"
    assert "aiConsent" not in profile
    assert post.get().to_dict()["nickname"] == "é"
    # 늦은 재전송은 이전 응답만 재생하고 현재 닉네임을 되돌리지 않는다.
    assert client.patch(route, headers=auth, json={"nickname": "é"}).json() == first.json()
    assert ref.get().to_dict()["nickname"] == "새이름"


def test_nickname_concurrent_canonical_claim_has_one_owner(local_firebase):
    _, ref, _, other, _ = local_firebase
    stores = [NicknameStore(ref.id), NicknameStore(other["localId"])]
    names = ["  e\u0301  ", "é"]
    keys = [str(uuid4()), str(uuid4())]

    def claim(index):
        try:
            stores[index].change(keys[index], NicknameRequest(nickname=names[index]))
            return index, "ok"
        except ApiError as error:
            if error.code == "STORAGE_UNAVAILABLE":
                assert error.retryable
            return index, error.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        replies = list(executor.map(claim, range(2)))
    # 에뮬레이터의 잠금 충돌이 SDK 재시도 예산을 소진하면 같은 키로 재전송한다.
    replies = [
        claim(index) if code == "STORAGE_UNAVAILABLE" else (index, code) for index, code in replies
    ]
    assert sorted(code for _, code in replies) == ["NICKNAME_TAKEN", "ok"]
    winner = next(index for index, code in replies if code == "ok")
    assert (
        ref._client.collection("nicknames").document("é").get().to_dict()["uid"]
        == stores[winner].user.id
    )
    assert stores[winner].user.get().to_dict()["nickname"] == "é"
    assert not stores[1 - winner].user.get().exists


def test_nickname_transaction_failure_keeps_original_profile_and_index(local_firebase, monkeypatch):
    client, ref, user, _, _ = local_firebase
    route = "/v1/users/me/nickname"
    assert (
        client.patch(route, headers=headers(user), json={"nickname": "기존이름"}).status_code == 200
    )
    previous = ref.get().to_dict()
    commit = Transaction._commit

    def unavailable(*args, **kwargs):
        raise ServiceUnavailable("simulated commit failure")

    monkeypatch.setattr(Transaction, "_commit", unavailable)
    response = client.patch(route, headers=headers(user), json={"nickname": "변경실패"})
    assert response.status_code == 503
    assert response.json()["error"]["retryable"] is True
    assert ref.get().to_dict() == previous
    assert ref._client.collection("nicknames").document("기존이름").get().exists
    assert not ref._client.collection("nicknames").document("변경실패").get().exists
    monkeypatch.setattr(Transaction, "_commit", commit)


def test_concurrent_renames_leave_one_index_for_the_profile(local_firebase):
    _, ref, _, _, _ = local_firebase
    stores = [NicknameStore(ref.id), NicknameStore(ref.id)]
    names = ["동시변경-" + uuid4().hex, "동시변경-" + uuid4().hex]
    keys = [str(uuid4()), str(uuid4())]

    def change(index):
        try:
            stores[index].change(keys[index], NicknameRequest(nickname=names[index]))
            return index, True
        except ApiError as error:
            assert error.code == "STORAGE_UNAVAILABLE" and error.retryable
            return index, False

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(change, range(2)))
    current = list(
        ref._client.collection("nicknames").where(filter=FieldFilter("uid", "==", ref.id)).stream()
    )
    assert len(current) <= 1
    if current:
        assert current[0].id == ref.get().to_dict()["nickname"]
    for index, success in outcomes:
        if not success:
            assert change(index) == (index, True)
    profile = ref.get().to_dict()
    indexes = list(
        ref._client.collection("nicknames").where(filter=FieldFilter("uid", "==", ref.id)).stream()
    )
    assert [snapshot.id for snapshot in indexes] == [profile["nickname"]]


def test_nickname_rename_releases_legacy_spelling_but_keeps_foreign_index(local_firebase):
    _, ref, _, other, _ = local_firebase
    suffix = uuid4().hex
    legacy_name = " e\u0301-" + suffix + " "
    canonical_name = "é-" + suffix
    index = ref._client.collection("nicknames")
    ref.set({"nickname": legacy_name})
    index.document(legacy_name).set({"uid": ref.id})
    index.document(canonical_name).set({"uid": other["localId"]})
    changed_name = "새이름-" + suffix
    NicknameStore(ref.id).change(str(uuid4()), NicknameRequest(nickname=changed_name))
    assert not index.document(legacy_name).get().exists
    assert index.document(canonical_name).get().to_dict()["uid"] == other["localId"]
    assert ref.get().to_dict()["nickname"] == changed_name


@pytest.mark.parametrize("nickname", ["", "  ", "/", "..", "__reserved__", "bad\nname", "가" * 501])
def test_invalid_nickname_is_rejected(local_firebase, nickname):
    client, ref, user, _, _ = local_firebase
    response = client.patch(
        "/v1/users/me/nickname", headers=headers(user), json={"nickname": nickname}
    )
    assert response.status_code == 422
    assert not ref.get().exists


def test_nickname_rejects_deleted_account_and_uid_input(local_firebase):
    client, ref, user, _, _ = local_firebase
    route = "/v1/users/me/nickname"
    response = client.patch(route, headers=headers(user), json={"nickname": "이름", "uid": "other"})
    assert response.status_code == 422
    ref._client.collection("accountDeletionJobs").document(ref.id).set({"status": "pending"})
    response = client.patch(route, headers=headers(user), json={"nickname": "이름"})
    assert response.status_code == 403
    assert not ref.get().exists


def test_profile_and_nickname_rules_protect_server_fields(local_firebase):
    client, ref, user, other, base = local_firebase
    profile_url = f"{base}/users/{ref.id}"
    assert write(profile_url, user, {"documentId": ref.id}).status_code == 200
    for changes in (
        {"documentId": other["localId"]},
        {"uid": ref.id},
        {"provider": "forged"},
        {"createdAt": datetime.now(UTC)},
        {"nickname": "단독변경"},
        {"nicknameLastChangedAt": datetime.now(UTC)},
        {"aiConsent": {"status": "granted"}},
    ):
        assert write(profile_url, user, changes, changes).status_code == 403
    assert write(profile_url, other, {"documentId": ref.id}, ["documentId"]).status_code == 403
    route = "/v1/users/me/nickname"
    assert (
        client.patch(route, headers=headers(user), json={"nickname": "서버등록"}).status_code == 200
    )
    nickname_url = f"{base}/nicknames/서버등록"
    assert httpx.get(nickname_url, headers=headers(user)).status_code == 200
    assert httpx.get(f"{base}/nicknames", headers=headers(user)).status_code == 403
    assert write(f"{base}/nicknames/단독생성", user, {"uid": ref.id}).status_code == 403
    assert write(nickname_url, user, {"uid": ref.id}, ["uid"]).status_code == 403
    assert httpx.delete(nickname_url, headers=headers(user)).status_code == 403
    assert httpx.delete(profile_url, headers=headers(user)).status_code == 403


def valid_post(uid, nickname="테스터"):
    return {
        "uid": uid,
        "content": "후기",
        "createdAt": datetime.now(UTC),
        "itemName": "헤드폰",
        "nickname": nickname,
        "resisted": True,
        "type": "review",
        "likedBy": [],
        "likesCount": 0,
    }


@pytest.mark.parametrize("field", ["itemName", "nickname", "resisted", "type"])
def test_post_rules_reject_missing_required_fields(local_firebase, field):
    client, ref, user, _, base = local_firebase
    data = valid_post(ref.id, register_nickname(client, user))
    del data[field]
    assert write(f"{base}/posts/{uuid4()}", user, data).status_code == 403


@pytest.mark.parametrize(
    "changes",
    [
        {"type": {}},
        {"resisted": "true"},
        {"nickname": 1},
        {"itemName": None},
        {"likesCount": 0.0},
        {"unknown": True},
        {"documentId": "wrong"},
    ],
)
def test_post_rules_reject_wrong_field_types(local_firebase, changes):
    client, ref, user, _, base = local_firebase
    data = valid_post(ref.id, register_nickname(client, user))
    assert write(f"{base}/posts/{uuid4()}", user, {**data, **changes}).status_code == 403


def test_post_update_validates_types_and_preserves_nickname_snapshot(local_firebase):
    client, ref, user, _, base = local_firebase
    url = f"{base}/posts/{uuid4()}"
    nickname = register_nickname(client, user)
    assert write(url, user, valid_post(ref.id, nickname)).status_code == 200
    for changes in (
        {"resisted": "false"},
        {"type": {}},
        {"nickname": "다른사람"},
        {"itemName": None},
    ):
        assert write(url, user, changes, changes).status_code == 403
    assert (
        write(
            url, user, {"content": "후기 수정", "resisted": False}, ["content", "resisted"]
        ).status_code
        == 200
    )


def test_modern_wish_updated_at_is_required_and_can_backfill_old_document(local_firebase):
    _, ref, user, _, base = local_firebase
    now = datetime.now(UTC)
    data = wish(now)
    data.pop("updatedAt")
    url = f"{base}/users/{ref.id}/wishItems/sample"
    assert write(url, user, data).status_code == 403
    ref.collection("wishItems").document("sample").set(data)
    assert (
        write(url, user, {"updatedAt": now + timedelta(seconds=1)}, ["updatedAt"]).status_code
        == 200
    )
    assert (
        write(url, user, {"updatedAt": now - timedelta(seconds=1)}, ["updatedAt"]).status_code
        == 403
    )


def test_consent_uses_agreed_at_and_preserves_legacy_replay(local_firebase):
    client, ref, user, _, _ = local_firebase
    previous = datetime.now(UTC) - timedelta(days=1)
    key = str(uuid4())
    legacy = {"status": "granted", "policyVersion": "1.0", "grantedAt": previous, "revokedAt": None}
    ref.set({"nickname": "기존이름", "aiConsent": legacy})
    ref.collection("aiOperations").document(f"consent-{key}").set(
        {
            "input": {"status": "granted", "policyVersion": "1.0"},
            "response": {"requestId": key, **legacy},
        }
    )
    replay = client.patch(
        "/v1/agent/consent",
        headers=headers(user, key),
        json={"status": "granted", "policyVersion": "1.0"},
    )
    assert replay.status_code == 200
    assert replay.json()["agreedAt"] == replay.json()["grantedAt"]
    revoked = client.patch("/v1/agent/consent", headers=headers(user), json={"status": "revoked"})
    assert revoked.status_code == 200, revoked.text
    stored = ref.get().to_dict()
    assert stored["nickname"] == "기존이름"
    assert stored["documentId"] == ref.id
    assert stored["aiConsent"]["agreedAt"] == previous
    assert "grantedAt" not in stored["aiConsent"]
    # 옛 동의 응답을 재생해도 현재 revoked 상태를 되돌리지 않는다.
    assert (
        client.patch(
            "/v1/agent/consent",
            headers=headers(user, key),
            json={"status": "granted", "policyVersion": "1.0"},
        ).status_code
        == 200
    )
    assert ref.get().to_dict()["aiConsent"]["status"] == "revoked"
    fresh = grant(client, user)
    assert fresh["agreedAt"] == fresh["grantedAt"]
    assert ref.get().to_dict()["aiConsent"]["agreedAt"] > previous


def test_required_indexes_cover_documented_query_scopes():
    path = Path(__file__).parents[1] / "deploy" / "firestore.indexes.json"
    definitions = json.loads(path.read_text(encoding="utf-8"))
    actual = {
        (
            index["collectionGroup"],
            index["queryScope"],
            tuple((field["fieldPath"], field["order"]) for field in index["fields"]),
        )
        for index in definitions["indexes"]
    }
    required = {
        ("wishItems", "COLLECTION", (("status", "ASCENDING"), ("expiresAt", "ASCENDING"))),
        ("wishItems", "COLLECTION", (("status", "ASCENDING"), ("expiresAt", "DESCENDING"))),
        ("wishItems", "COLLECTION", (("status", "ASCENDING"), ("decidedAt", "DESCENDING"))),
        ("wishItems", "COLLECTION_GROUP", (("status", "ASCENDING"), ("expiresAt", "ASCENDING"))),
        (
            "aiCoaching",
            "COLLECTION_GROUP",
            (("status", "ASCENDING"), ("leaseExpiresAt", "ASCENDING")),
        ),
        ("aiCoaching", "COLLECTION", (("wishItemId", "ASCENDING"), ("createdAt", "DESCENDING"))),
        ("posts", "COLLECTION", (("uid", "ASCENDING"), ("createdAt", "DESCENDING"))),
    }
    assert required <= actual
