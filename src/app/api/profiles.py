"""DB 설계서의 서버 닉네임 트랜잭션을 제공하는 인증 API."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies import current_user, request_id
from app.api.error_responses import ErrorResponse
from app.profiles.nicknames import NicknameRequest, NicknameResponse, NicknameStore

router = APIRouter(prefix="/v1/users/me", tags=["profile"])


@router.patch(
    "/nickname",
    response_model=NicknameResponse,
    summary="내 닉네임 등록 또는 변경",
    responses={
        401: {"model": ErrorResponse, "description": "INVALID_TOKEN · 인증 필요"},
        403: {"model": ErrorResponse, "description": "FORBIDDEN · 탈퇴 처리 중"},
        409: {"model": ErrorResponse, "description": "NICKNAME_TAKEN / IDEMPOTENCY_CONFLICT"},
        422: {"model": ErrorResponse, "description": "INVALID_INPUT / INVALID_REQUEST_ID"},
        503: {"model": ErrorResponse, "description": "STORAGE_UNAVAILABLE · 저장소 오류"},
    },
)
def nickname(
    body: NicknameRequest,
    uid: Annotated[str, Depends(current_user)],
    key: Annotated[str, Depends(request_id)],
) -> dict:
    """닉네임 인덱스와 프로필을 함께 갱신합니다. AI 사용 동의·사용량과 무관합니다."""
    return NicknameStore(uid).change(key, body)
