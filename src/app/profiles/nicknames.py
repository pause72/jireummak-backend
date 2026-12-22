"""정규화된 닉네임 인덱스와 사용자 프로필을 한 트랜잭션에서 변경한다."""

import re
from datetime import UTC, datetime, timedelta
from unicodedata import category, normalize

from firebase_admin import firestore
from google.api_core.exceptions import Aborted
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.errors import ApiError
from app.infrastructure.firebase import firestore_client


def normalized_nickname(value: str) -> str:
    value = normalize("NFC", value.strip())
    # 닉네임을 문서 ID로 사용하므로 Firestore 경로·예약 이름과 제어 문자는 거절한다.
    if (
        not value
        or len(value.encode("utf-8")) > 1500
        or "/" in value
        or value in {".", ".."}
        or re.fullmatch(r"__.*__", value)
        or any(category(char).startswith("C") for char in value)
    ):
        raise ValueError("Invalid nickname")
    return value


class NicknameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nickname: str = Field(description="앞뒤 공백 제거·NFC 정규화 후 등록할 닉네임입니다.")

    @field_validator("nickname")
    @classmethod
    def normalize_value(cls, value: str) -> str:
        return normalized_nickname(value)


class NicknameResponse(BaseModel):
    requestId: str
    nickname: str
    nicknameLastChangedAt: datetime


class NicknameStore:
    def __init__(self, uid: str):
        self.db = firestore_client()
        self.user = self.db.collection("users").document(uid)

    def change(self, request_id: str, body: NicknameRequest) -> dict:
        operation = self.user.collection("aiOperations").document(f"nickname-{request_id}")
        target = self.db.collection("nicknames").document(body.nickname)

        def save(tx):
            account = self.user.get(transaction=tx, timeout=3).to_dict() or {}
            deletion = (
                self.db.collection("accountDeletionJobs")
                .document(self.user.id)
                .get(transaction=tx, timeout=3)
            )
            if account.get("deletionPending") or deletion.exists:
                raise ApiError(403, "FORBIDDEN", "탈퇴 처리 중인 계정입니다.")
            prior = operation.get(transaction=tx, timeout=3).to_dict()
            if prior:
                if prior["nickname"] != body.nickname:
                    raise ApiError(
                        409, "IDEMPOTENCY_CONFLICT", "같은 요청 ID의 입력이 변경되었습니다."
                    )
                return prior["response"]

            claimed = target.get(transaction=tx, timeout=3)
            if claimed.exists and (claimed.to_dict() or {}).get("uid") != self.user.id:
                raise ApiError(409, "NICKNAME_TAKEN", "이미 사용 중인 닉네임입니다.")

            # 기존 비정규화 인덱스도 본인 소유일 때만 해제한다. 모든 읽기는 쓰기 전에 끝낸다.
            old_names = set()
            old_name = account.get("nickname")
            if isinstance(old_name, str):
                try:
                    old_names.add(normalized_nickname(old_name))
                    if "/" not in old_name and old_name and len(old_name.encode("utf-8")) <= 1500:
                        old_names.add(old_name)
                except ValueError:
                    pass
            previous = [
                self.db.collection("nicknames").document(name).get(transaction=tx, timeout=3)
                for name in old_names
                if name != body.nickname
            ]
            now = datetime.now(UTC)
            changed_at = account.get("nicknameLastChangedAt")
            if old_name != body.nickname or not isinstance(changed_at, datetime):
                changed_at = now
            response = {
                "requestId": request_id,
                "nickname": body.nickname,
                "nicknameLastChangedAt": changed_at,
            }
            for snapshot in previous:
                if (snapshot.to_dict() or {}).get("uid") == self.user.id:
                    tx.delete(snapshot.reference)
            tx.set(target, {"documentId": body.nickname, "uid": self.user.id})
            tx.set(
                self.user,
                {
                    "documentId": self.user.id,
                    "nickname": body.nickname,
                    "nicknameLastChangedAt": changed_at,
                },
                merge=True,
            )
            tx.set(
                operation,
                {
                    "nickname": body.nickname,
                    "response": response,
                    "retentionExpiresAt": now + timedelta(days=90),
                },
            )
            return response

        try:
            return firestore.transactional(save)(self.db.transaction(max_attempts=3))
        except ValueError as error:
            if not isinstance(error.__cause__, Aborted):
                raise
            raise ApiError(
                503,
                "STORAGE_UNAVAILABLE",
                "저장소가 혼잡합니다. 다시 시도해 주세요.",
                retryable=True,
            ) from error
