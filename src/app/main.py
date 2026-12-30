import logging
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from pydantic import BaseModel, Field

from app.api.body_limit import RequestBodyLimitMiddleware
from app.api.dependencies import request_id_value
from app.api.error_responses import ErrorResponse, error_response
from app.api.middleware import RequestSafetyMiddleware
from app.api.profiles import router as profile_router
from app.api.routes import router
from app.core.errors import ApiError

logging.basicConfig(level=logging.INFO)

app = FastAPI(
    title="지름막 AI 백엔드",
    version="0.1.0",
    responses={
        413: {
            "model": ErrorResponse,
            "description": "PAYLOAD_TOO_LARGE · HTTP 본문 크기 상한 초과 (기본 64KiB)",
        }
    },
    description=(
        "구매 보류 항목에 대한 AI 코칭 API입니다.\n\n"
        "**테스트 순서**: `GET /health` → **Authorize** → AI 사용 동의 → 코칭 요청. "
        "각 API에서 **Try it out → Execute**를 누르세요."
    ),
    openapi_tags=[
        {"name": "system", "description": "서버 상태 확인"},
        {"name": "agent", "description": "AI 동의·코칭·기록 삭제"},
        {"name": "profile", "description": "사용자 닉네임 관리"},
    ],
)
app.include_router(router)
app.include_router(profile_router)
app.add_middleware(RequestBodyLimitMiddleware)
app.add_middleware(RequestSafetyMiddleware)
logger = logging.getLogger(__name__)


class HealthResponse(BaseModel):
    status: Literal["ok"] = Field(description="웹 서버가 응답할 수 있는 상태라는 뜻입니다.")
    service: str = Field(description="응답한 서비스 이름입니다.")
    version: str = Field(description="실행 중인 애플리케이션 빌드 버전입니다.")


@app.exception_handler(ApiError)
async def api_error(request: Request, error: ApiError):
    return error_response(error, request_id_value(request.headers.get("X-Request-Id")))


@app.exception_handler(RequestValidationError)
async def invalid_body(request: Request, error: RequestValidationError):
    # FastAPI의 기본 오류에는 입력 원문이 포함될 수 있다.
    if request_id_value(request.headers.get("X-Request-Id")) is None:
        return await api_error(
            request, ApiError(422, "INVALID_REQUEST_ID", "X-Request-Id는 UUID v4여야 합니다.")
        )
    return await api_error(request, ApiError(422, "INVALID_INPUT", "입력 항목을 확인해 주세요."))


@app.exception_handler(GoogleAPIError)
@app.exception_handler(GoogleAuthError)
async def storage_error(request: Request, error: Exception):
    logger.warning(
        "Firestore request failed request_id=%s type=%s",
        request_id_value(request.headers.get("X-Request-Id")),
        type(error).__name__,
    )
    return await api_error(
        request,
        ApiError(503, "STORAGE_UNAVAILABLE", "저장소에 연결할 수 없습니다.", retryable=True),
    )


@app.get(
    "/health",
    tags=["system"],
    summary="서버가 켜져 있는지 확인",
    response_description="서버 상태·서비스 이름·빌드 버전",
    responses={
        200: {
            "content": {
                "application/json": {
                    "example": {
                        "status": "ok",
                        "service": "jireummak-ai-backend",
                        "version": "0.1.0",
                    }
                }
            }
        }
    },
)
def health() -> HealthResponse:
    """인증 없이 서버 응답 상태를 확인합니다."""
    return HealthResponse(status="ok", service="jireummak-ai-backend", version=app.version)
