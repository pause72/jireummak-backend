"""Notion API 설계서 v1.8의 AI 코칭과 기록 관리 엔드포인트."""

import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import current_user, request_id, request_id_value
from app.api.error_responses import ErrorResponse
from app.coaching.agents import graph
from app.coaching.agents.guardrails import CRISIS_MESSAGE, allowed_input, crisis_input
from app.coaching.contracts import (
    AdviceRequest,
    AdviceResponse,
    ConsentRequest,
    ConsentResponse,
    FeedbackRequest,
    FeedbackResponse,
)
from app.coaching.store import CoachingStore
from app.core.deadline import check_deadline, current_deadline
from app.core.errors import ApiError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/agent", tags=["agent"])
RequestId = Annotated[str, Depends(request_id)]
UserId = Annotated[str, Depends(current_user)]


def error_docs(description: str) -> dict:
    """Swagger에 공통 오류 형식을 표시한다."""
    return {"model": ErrorResponse, "description": description}


_COMMON_ERRORS = {
    401: error_docs("INVALID_TOKEN · Firebase ID Token 확인"),
    500: error_docs("INTERNAL_ERROR · 서버 오류"),
    503: error_docs("STORAGE_UNAVAILABLE · 저장소 연결 오류"),
}
_HEADER_ERROR = "INVALID_REQUEST_ID · UUID v4 확인"


@router.patch(
    "/consent",
    response_model=ConsentResponse,
    summary="1. AI 사용 동의 또는 철회",
    response_description="저장된 동의 상태와 정책 버전",
    responses={
        **_COMMON_ERRORS,
        403: error_docs("CONSENT_REQUIRED · 현재 정책 버전 확인"),
        409: error_docs("IDEMPOTENCY_CONFLICT · 같은 ID에 다른 입력"),
        422: error_docs(f"{_HEADER_ERROR} / INVALID_INPUT · 입력 형식 오류"),
    },
)
def consent(body: ConsentRequest, uid: UserId, key: RequestId) -> dict:
    """코칭 전에 `granted`로 동의합니다. `revoked`는 동의를 철회합니다."""
    return CoachingStore(uid).set_consent(key, body)


@router.post(
    "/advice",
    response_model=AdviceResponse,
    summary="2. 구매 코칭·회고·인사이트·추천 질문 요청",
    response_description="저장된 코칭 답변, 답변 생성 경로, 사용량",
    responses={
        **_COMMON_ERRORS,
        403: error_docs("CONSENT_REQUIRED · AI 사용 동의 필요"),
        404: error_docs("WISH_ITEM_NOT_FOUND / CONTEXT_NOT_FOUND · 내 항목 또는 구매 기록 확인"),
        409: error_docs(
            "WISH_ITEM_NOT_ACTIVE · 보류가 끝난 항목 / "
            "REQUEST_PROCESSING · 처리 중 / REQUEST_CANCELLED · 취소된 요청 / "
            "IDEMPOTENCY_CONFLICT · 같은 ID에 다른 입력"
        ),
        422: error_docs(
            f"{_HEADER_ERROR} / INVALID_INPUT · 입력 형식 오류 / "
            "GUARDRAIL_BLOCKED · 지원하지 않는 질문 또는 위험 질문의 안전 안내"
        ),
        429: error_docs("RATE_LIMITED / QUOTA_EXCEEDED · Retry-After 확인"),
        504: error_docs("PROVIDER_TIMEOUT / PROCESSING_TIMEOUT · 처리 시간 초과"),
    },
)
async def advice(body: AdviceRequest, uid: UserId, key: RequestId) -> AdviceResponse:
    """adviceType으로 코칭·결정 회고·소비 인사이트·추천 질문을 선택합니다.

    외부 AI의 공용 비용 예산이 소진되면 사용량을 차감하지 않는 규칙 응답을 제공합니다.
    """
    # 기존 오류 envelope를 유지하되 위험 질문에는 구매 입력 수정 문구 대신 안전 안내를 준다.
    if crisis_input(body.userMessage):
        raise ApiError(422, "GUARDRAIL_BLOCKED", CRISIS_MESSAGE)
    if not allowed_input(body.userMessage):
        raise ApiError(422, "GUARDRAIL_BLOCKED", "구매를 고민하는 내용만 입력해 주세요.")

    # 동기 Firestore 호출은 스레드에서 실행한다.
    store = await run_in_threadpool(CoachingStore, uid)
    check_deadline()
    claim = await run_in_threadpool(store.claim, key, body)
    if isinstance(claim, AdviceResponse):
        # 완료된 요청에는 저장된 답변을 반환한다.
        return claim

    deadline = current_deadline.get()
    if deadline is not None:
        deadline.cleanup = lambda: store.fail(key, claim.token, "PROVIDER_TIMEOUT")
    check_deadline()

    # 트랜잭션은 재시도될 수 있으므로 네트워크 모델 호출을 트랜잭션 밖에서 수행한다.
    try:
        async with asyncio.timeout(23):
            result = await graph.generate(claim.context)
    except TimeoutError as error:
        retryable = await record_failure(store, key, claim.token, "PROVIDER_TIMEOUT")
        raise ApiError(
            504, "PROVIDER_TIMEOUT", "AI 응답 시간이 초과되었습니다.", retryable=retryable
        ) from error
    except Exception:
        await record_failure(store, key, claim.token, "INTERNAL_ERROR")
        raise
    # 저장 직전에 요청 상태와 동의를 다시 확인한다.
    check_deadline()
    return await run_in_threadpool(store.finish, key, claim.token, result)


async def record_failure(store: CoachingStore, key: str, token: str, code: str) -> bool:
    try:
        return await run_in_threadpool(store.fail, key, token, code)
    except (GoogleAPIError, GoogleAuthError, ApiError, ValueError):
        # 저장 장애는 lease 복구 경로에서 처리한다. 질문, 답변, SDK 예외 원문은 기록하지 않는다.
        logger.warning("AI failure status could not be saved request_id=%s code=%s", key, code)
        return True


@router.post(
    "/feedback",
    response_model=FeedbackResponse,
    summary="AI 답변에 피드백 남기기",
    response_description="저장된 피드백 ID와 최초 저장·갱신 여부",
    responses={
        **_COMMON_ERRORS,
        403: error_docs("CONSENT_REQUIRED · AI 사용 동의 필요"),
        404: error_docs("ADVICE_NOT_FOUND · 내 답변 ID 확인"),
        409: error_docs(
            "ADVICE_NOT_COMPLETED · 완료된 답변만 평가 가능 / "
            "IDEMPOTENCY_CONFLICT · 같은 ID에 다른 입력"
        ),
        422: error_docs(f"{_HEADER_ERROR} / INVALID_INPUT · 평가 또는 의견 형식 오류"),
    },
)
def feedback(body: FeedbackRequest, uid: UserId, key: RequestId) -> FeedbackResponse:
    """완료된 내 답변을 평가합니다. 새 요청 ID를 보내면 평가를 갱신합니다."""
    return CoachingStore(uid).save_feedback(key, body)


@router.delete(
    "/advice/{target_id}",
    status_code=204,
    summary="코칭 답변 한 건 삭제",
    response_description="삭제 완료",
    responses={
        **_COMMON_ERRORS,
        403: error_docs("FORBIDDEN · 탈퇴 처리 중인 계정"),
        404: error_docs("NOT_FOUND · 내 답변 ID 확인"),
        409: error_docs("IDEMPOTENCY_CONFLICT · 같은 삭제 요청 ID에 다른 답변 ID"),
        422: error_docs(_HEADER_ERROR),
    },
)
def delete_advice(
    target_id: Annotated[
        str,
        Path(description="삭제할 답변의 adviceId"),
    ],
    uid: UserId,
    key: RequestId,
) -> Response:
    """답변과 연결된 피드백을 삭제합니다. 헤더에는 삭제 작업용 UUID를 입력하세요."""
    target_id = request_id_value(target_id)
    if target_id is None:
        raise ApiError(404, "NOT_FOUND", "AI 기록을 찾을 수 없습니다.")
    CoachingStore(uid).remove(target_id, request_id=key)
    return Response(status_code=204)


@router.delete(
    "/data",
    status_code=204,
    summary="내 AI 코칭 기록 전체 삭제",
    response_description="전체 삭제 완료",
    responses={
        **_COMMON_ERRORS,
        403: error_docs("FORBIDDEN · 탈퇴 처리 중인 계정"),
        207: error_docs("DELETE_PARTIAL_FAILURE · 같은 X-Request-Id로 재시도"),
        422: error_docs(_HEADER_ERROR),
    },
)
def delete_data(uid: UserId, key: RequestId) -> Response:
    """내 코칭 답변과 피드백을 모두 삭제합니다. 구매 보류 항목과 사용량은 유지됩니다."""
    CoachingStore(uid).clear_data(key)
    return Response(status_code=204)
