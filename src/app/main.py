import asyncio
import logging
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from pydantic import BaseModel, Field

from app.api.dependencies import request_id_value
from app.api.error_responses import error_response
from app.api.routes import router
from app.core.errors import ApiError

logging.basicConfig(level=logging.INFO)

app = FastAPI(
    title="지름막 AI 백엔드",
    version="0.1.0",
    description=(
        "구매 보류 항목에 대한 AI 코칭 API입니다.\n\n"
        "**테스트 순서**: `GET /health` → **Authorize** → AI 사용 동의 → 코칭 요청. "
        "각 API에서 **Try it out → Execute**를 누르세요."
    ),
    openapi_tags=[
        {"name": "system", "description": "서버 상태 확인"},
        {"name": "agent", "description": "AI 동의·코칭·기록 삭제"},
    ],
)
app.include_router(router)
logger = logging.getLogger(__name__)


class HealthResponse(BaseModel):
    status: Literal["ok"] = Field(description="웹 서버가 응답할 수 있는 상태라는 뜻입니다.")
    service: str = Field(description="응답한 서비스 이름입니다.")
    version: str = Field(description="실행 중인 애플리케이션 빌드 버전입니다.")


@app.middleware("http")
async def redact_unexpected_errors(request: Request, call_next):
    try:
        if request.method == "POST" and request.url.path == "/v1/agent/advice":
            # 공급자별 예산에 인증과 Firestore 왕복 시간을 포함한 API 전체 상한을 둔다.
            # 마감 직전 커밋된 요청은 클라이언트가 같은 ID로 재요청해 결과를 확인할 수 있다.
            async with asyncio.timeout(25):
                return await call_next(request)
        return await call_next(request)
    except TimeoutError:
        return await api_error(
            request,
            ApiError(504, "PROVIDER_TIMEOUT", "AI 처리 시간이 초과되었습니다.", retryable=True),
        )
    except Exception as error:
        logger.error(
            "Unexpected request error request_id=%s type=%s",
            request_id_value(request.headers.get("X-Request-Id")),
            type(error).__name__,
        )
        return await api_error(
            request, ApiError(500, "INTERNAL_ERROR", "요청을 처리하지 못했습니다.")
        )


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
