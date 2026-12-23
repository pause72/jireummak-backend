"""닉네임 등록 API와 실제 클라이언트 쓰기로 게시물 사칭 차단을 검증한다."""

from uuid import uuid4

import httpx
import pytest
from test_firestore_emulator import headers
from test_firestore_emulator import local_firebase as local_firebase
from test_review_regressions import valid_post
from test_rules import register_nickname, write


@pytest.mark.parametrize("forged_name", ["other_user", "unregistered"])
def test_post_creation_rejects_forged_nickname(local_firebase, forged_name):
    client, ref, user, other, base = local_firebase
    own = register_nickname(client, user)
    other_name = register_nickname(client, other)
    forged = other_name if forged_name == "other_user" else f"미등록-{uuid4().hex}"
    post = ref._client.collection("posts").document(str(uuid4()))
    url = f"{base}/posts/{post.id}"

    denied = write(url, user, valid_post(ref.id, forged))
    assert denied.status_code == 403, denied.text
    assert not post.get().exists
    accepted = write(url, user, valid_post(ref.id, own))
    assert accepted.status_code == 200, accepted.text
    assert post.get().to_dict()["nickname"] == own
    assert post.get().to_dict()["uid"] == ref.id


@pytest.mark.parametrize(
    "profile",
    [
        None,
        {},
        {"aiConsent": {"status": "granted", "policyVersion": "1.0"}},
        {"nickname": None},
        {"nickname": ""},
        {"nickname": "   "},
        {"nickname": 123},
        {"nickname": []},
        {"nickname": "가짜/경로"},
    ],
    ids=["absent", "id_only", "consent_only", "null", "empty", "spaces", "int", "list", "slash"],
)
def test_post_creation_requires_registered_profile(local_firebase, profile):
    _, ref, user, _, base = local_firebase
    if profile is not None:
        # Admin SDK로 기존의 미등록·잘못된 프로필을 재현한다.
        ref.set({"documentId": ref.id, **profile})
    value = (profile or {}).get("nickname")
    nickname = value if isinstance(value, str) else "익명"
    post = ref._client.collection("posts").document(str(uuid4()))
    denied = write(f"{base}/posts/{post.id}", user, valid_post(ref.id, nickname))
    assert denied.status_code == 403, denied.text
    assert not post.get().exists
    assert ref.get().exists == (profile is not None)


@pytest.mark.parametrize("index_state", ["missing", "foreign_owner", "missing_uid"])
def test_post_creation_requires_owned_nickname_index(local_firebase, index_state):
    client, ref, user, other, base = local_firebase
    nickname = register_nickname(client, user)
    index = ref._client.collection("nicknames").document(nickname)
    if index_state == "missing":
        index.delete()
    elif index_state == "foreign_owner":
        index.update({"uid": other["localId"]})
    else:
        index.set({"documentId": nickname})

    post = ref._client.collection("posts").document(str(uuid4()))
    denied = write(f"{base}/posts/{post.id}", user, valid_post(ref.id, nickname))
    assert denied.status_code == 403, denied.text
    assert not post.get().exists

    # 소유권을 확인할 수 없는 인덱스는 덮어쓰지 않고 다른 이름을 등록한다.
    if index_state != "missing":
        response = client.patch(
            "/v1/users/me/nickname", headers=headers(user), json={"nickname": nickname}
        )
        assert response.status_code == 409
        expected_owner = other["localId"] if index_state == "foreign_owner" else None
        assert index.get().to_dict().get("uid") == expected_owner
        replacement = register_nickname(client, user)
        data = valid_post(ref.id, replacement)
    else:
        # 사라진 본인 인덱스는 새 작업 ID로 같은 이름을 등록해 복구할 수 있다.
        register_nickname(client, user, nickname)
        data = valid_post(ref.id, nickname)
    assert write(f"{base}/posts/{post.id}", user, data).status_code == 200


def test_nickname_registration_enables_post_without_ai_consent(local_firebase):
    client, ref, user, _, base = local_firebase
    nickname = f"등록예정-{uuid4().hex}"
    url = f"{base}/posts/{uuid4()}"
    data = valid_post(ref.id, nickname)
    assert write(url, user, data).status_code == 403
    assert not ref.get().exists
    assert register_nickname(client, user, nickname) == nickname
    assert "aiConsent" not in ref.get().to_dict()
    assert write(url, user, data).status_code == 200


@pytest.mark.parametrize("variant", ["untrimmed", "nfd"])
def test_post_creation_uses_exact_canonical_nickname(local_firebase, variant):
    client, ref, user, _, base = local_firebase
    suffix = uuid4().hex
    canonical = register_nickname(client, user, f"  e\u0301-{suffix}  ")
    assert canonical == f"é-{suffix}"
    supplied = f"  {canonical}  " if variant == "untrimmed" else f"e\u0301-{suffix}"
    url = f"{base}/posts/{uuid4()}"
    assert write(url, user, valid_post(ref.id, supplied)).status_code == 403
    assert write(url, user, valid_post(ref.id, canonical)).status_code == 200


def test_post_snapshot_survives_rename_and_nickname_reuse(local_firebase):
    client, ref, user, other, base = local_firebase
    old_name = register_nickname(client, user)
    post = ref._client.collection("posts").document(str(uuid4()))
    url = f"{base}/posts/{post.id}"
    assert write(url, user, valid_post(ref.id, old_name)).status_code == 200

    new_name = register_nickname(client, user)
    # 해제된 이름을 다른 UID가 등록해도 기존 게시물 소유자는 달라지지 않는다.
    register_nickname(client, other, old_name)
    new_url = f"{base}/posts/{uuid4()}"
    assert write(new_url, user, valid_post(ref.id, old_name)).status_code == 403
    assert write(new_url, user, valid_post(ref.id, new_name)).status_code == 200
    assert write(url, user, {"content": "변경 후에도 수정 가능"}, ["content"]).status_code == 200
    assert write(url, user, {"nickname": new_name}, ["nickname"]).status_code == 403
    assert write(url, other, {"content": "사칭 수정"}, ["content"]).status_code == 403
    assert httpx.delete(url, headers=headers(other)).status_code == 403
    changes = {"likedBy": [other["localId"]], "likesCount": 1}
    assert write(url, other, changes, changes).status_code == 200
    snapshot = post.get().to_dict()
    assert snapshot["nickname"] == old_name
    assert snapshot["uid"] == ref.id
    assert httpx.delete(url, headers=headers(user)).status_code == 200


def test_legacy_post_remains_usable_without_registered_profiles(local_firebase):
    _, ref, user, other, base = local_firebase
    post = ref._client.collection("posts").document(str(uuid4()))
    post.set(valid_post(ref.id, "이전 표시명"))
    url = f"{base}/posts/{post.id}"
    assert not ref.get().exists
    assert not ref._client.collection("users").document(other["localId"]).get().exists
    assert httpx.get(url).status_code == 200
    assert write(url, user, {"content": "기존 글 수정"}, ["content"]).status_code == 200
    assert write(url, user, {"nickname": "익명"}, ["nickname"]).status_code == 403
    changes = {"likedBy": [other["localId"]], "likesCount": 1}
    assert write(url, other, changes, changes).status_code == 200
    changes = {"likedBy": [], "likesCount": 0}
    assert write(url, other, changes, changes).status_code == 200
    assert post.get().to_dict()["nickname"] == "이전 표시명"
    assert httpx.delete(url, headers=headers(user)).status_code == 200
