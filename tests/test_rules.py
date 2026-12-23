from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from google.cloud.firestore_v1._helpers import encode_dict
from google.cloud.firestore_v1.types import Document
from google.protobuf.json_format import MessageToDict
from test_firestore_emulator import headers
from test_firestore_emulator import local_firebase as local_firebase


def write(url, user, data, mask=()):
    document = Document(fields=encode_dict(data))
    return httpx.patch(
        url,
        headers=headers(user),
        json=MessageToDict(document._pb),
        params=[("updateMask.fieldPaths", key) for key in mask],
    )


def register_nickname(client, user, nickname=None):
    response = client.patch(
        "/v1/users/me/nickname",
        headers=headers(user),
        json={"nickname": nickname or f"작성자-{uuid4().hex}"},
    )
    assert response.status_code == 200, response.text
    return response.json()["nickname"]


def wish(now):
    return {
        "name": "헤드폰",
        "price": 849000,
        "reason": "출퇴근용",
        "createdAt": now,
        "updatedAt": now,
        "startedAt": now,
        "expiresAt": now + timedelta(hours=72),
        "extendedCount": 0,
        "status": "waiting",
        "decision": None,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"price": -1},
        {"price": 1.5},
        {"status": "invalid"},
        {"name": ""},
        {"status": "decided", "decision": "invalid"},
        {"extendedCount": 1},
    ],
)
def test_wish_creation_rejects_invalid_fields(local_firebase, changes):
    _, ref, user, _, base = local_firebase
    url = f"{base}/users/{ref.id}/wishItems/{uuid4()}"
    reply = write(url, user, {**wish(datetime.now(UTC)), **changes})
    assert reply.status_code == 403, reply.text


def test_wish_timestamps_and_state_transitions(local_firebase):
    _, ref, user, other, base = local_firebase
    now = datetime.now(UTC)
    data = wish(now)
    url = f"{base}/users/{ref.id}/wishItems/{uuid4()}"
    assert write(url, user, data).status_code == 200
    for changes in (
        {"createdAt": now - timedelta(hours=1)},
        {"startedAt": now - timedelta(hours=1)},
        {"expiresAt": now + timedelta(days=10)},
        {"extendedCount": 2},
        {"status": "expired"},
        {"status": "decided", "decision": None},
    ):
        assert write(url, user, changes, changes).status_code == 403
    assert write(url, other, {"name": "changed"}, ["name"]).status_code == 403
    # 서버 현재 시각 + 72시간 안에서만 활성 항목의 보류 연장을 허용한다.
    assert (
        write(
            url,
            user,
            {
                "expiresAt": datetime.now(UTC) + timedelta(hours=72),
                "extendedCount": 1,
                "updatedAt": datetime.now(UTC),
            },
            ["expiresAt", "extendedCount", "updatedAt"],
        ).status_code
        == 200
    )
    changes = {
        "status": "decided",
        "decision": "skipped",
        "decidedAt": datetime.now(UTC),
        "updatedAt": datetime.now(UTC),
    }
    assert write(url, user, changes, changes).status_code == 200
    assert (
        write(
            url,
            user,
            {"status": "waiting", "decision": None, "decidedAt": None},
            ["status", "decision", "decidedAt"],
        ).status_code
        == 403
    )
    assert write(url, user, {"decision": "purchased"}, ["decision"]).status_code == 403


@pytest.mark.parametrize("price", [None, 0.0, 849000.0])
def test_legacy_wish_writes_remain_compatible(local_firebase, price):
    _, ref, user, _, base = local_firebase
    data = {
        "name": "기존 앱 항목",
        "createdAt": datetime.now(UTC),
        "status": "waiting",
        "price": price,
        "reason": None,
        "buyReasons": [],
        "resistReasons": [],
    }
    url = f"{base}/users/{ref.id}/wishItems/{uuid4()}"
    assert write(url, user, data).status_code == 200
    assert (
        write(
            url,
            user,
            {"status": "purchased", "decidedAt": datetime.now(UTC)},
            ["status", "decidedAt"],
        ).status_code
        == 200
    )
    assert write(url, user, {"createdAt": datetime.now(UTC)}, ["createdAt"]).status_code == 403
    assert write(url, user, {"decidedAt": datetime.now(UTC)}, ["decidedAt"]).status_code == 403


def test_goal_amounts_and_creation_time(local_firebase):
    _, ref, user, _, base = local_firebase
    now = datetime.now(UTC)
    url = f"{base}/users/{ref.id}/savingsGoals/{uuid4()}"
    data = {"title": "저축 목표", "createdAt": now, "targetAmount": 1000000, "currentAmount": 0}
    for changes in ({"currentAmount": -1}, {"targetAmount": -1}, {"targetAmount": 1.5}):
        assert write(url, user, {**data, **changes}).status_code == 403
    assert write(url, user, data).status_code == 200
    assert (
        write(url, user, {"createdAt": now - timedelta(days=1)}, ["createdAt"]).status_code == 403
    )
    assert write(url, user, {"currentAmount": -1}, ["currentAmount"]).status_code == 403
    assert write(url, user, {"currentAmount": 10000}, ["currentAmount"]).status_code == 200


def test_posts_initial_likes_and_immutable_creation_time(local_firebase):
    client, ref, user, other, base = local_firebase
    nickname = register_nickname(client, user)
    data = {
        "uid": ref.id,
        "content": "후기",
        "createdAt": datetime.now(UTC),
        "likedBy": [],
        "likesCount": 0,
        "itemName": "헤드폰",
        "nickname": nickname,
        "resisted": True,
        "type": "review",
    }
    url = f"{base}/posts/{uuid4()}"
    for changes in (
        {"likesCount": 999},
        {"likedBy": [other["localId"]], "likesCount": 1},
        {"uid": other["localId"]},
        {"content": ""},
    ):
        assert write(url, user, {**data, **changes}).status_code == 403
    assert write(url, user, data).status_code == 200
    assert write(url, user, {"createdAt": datetime.now(UTC)}, ["createdAt"]).status_code == 403
    assert write(url, user, {"content": "수정한 후기"}, ["content"]).status_code == 200
