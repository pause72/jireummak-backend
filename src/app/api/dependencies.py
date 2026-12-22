"""개인화 API의 Firebase 인증과 요청 ID 검증."""

from typing import Annotated
from uuid import RFC_4122, UUID

from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth
from firebase_admin.exceptions import FirebaseError
from google.auth.exceptions import GoogleAuthError

from app.core.errors import ApiError
from app.infrastructure.firebase import firebase_app

bearer = HTTPBearer(
    auto_error=False,
    scheme_name="FirebaseIDToken",
    bearerFormat="Firebase ID Token",
    description="Authorize에 Firebase ID Token을 붙여 넣으세요.",
)


def request_id_value(value: str | None) -> str | None:
    if not value:
        return None
    try:
        uid = UUID(value)
    except ValueError:
        return None
    if uid.version != 4 or uid.variant != RFC_4122 or str(uid) != value.lower():
        return None
    return str(uid)


def request_id(
    value: Annotated[
        str,
        Header(
            alias="X-Request-Id",
            description="작업별 UUID v4. 같은 요청을 재시도할 때는 기존 값과 입력을 사용하세요.",
            examples=["550e8400-e29b-41d4-a716-446655440000"],
        ),
    ],
) -> str:
    # Header로 선언해야 Swagger의 Try it out에 실제 입력 칸이 생성된다.
    result = request_id_value(value)
    if result is None:
        raise ApiError(422, "INVALID_REQUEST_ID", "X-Request-Id는 UUID v4여야 합니다.")
    return result


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    invalid = ApiError(401, "INVALID_TOKEN", "유효한 Firebase ID Token이 필요합니다.")
    if not credentials:
        raise invalid
    try:
        # 인증은 Firebase SDK에 맡기고, 클라이언트 본문의 UID는 권한에 사용하지 않는다.
        return auth.verify_id_token(
            credentials.credentials, app=firebase_app(), check_revoked=True
        )["uid"]
    except (
        auth.InvalidIdTokenError,
        auth.UserDisabledError,
        auth.UserNotFoundError,
        ValueError,
    ) as error:
        raise invalid from error
    except (FirebaseError, GoogleAuthError) as error:
        raise ApiError(
            503, "STORAGE_UNAVAILABLE", "Firebase에 연결할 수 없습니다.", retryable=True
        ) from error
