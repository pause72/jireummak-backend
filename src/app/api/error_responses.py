"""공통 오류를 HTTP 응답과 Swagger 스키마로 변환한다."""

from datetime import UTC, datetime
from math import ceil

from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.errors import ApiError


class ErrorDetail(BaseModel):
    code: str = Field(description="실패 원인을 프로그램에서 구분할 때 사용하는 코드입니다.")
    message: str = Field(description="사용자에게 보여줄 안내 문구입니다.")
    requestId: str | None = Field(description="유효한 요청 ID가 없으면 null입니다.")
    retryable: bool = Field(description="같은 요청을 다시 시도할 수 있는지 나타냅니다.")
    resetAt: datetime | None = Field(
        default=None, description="횟수 제한에 걸렸을 때 다음 요청이 가능한 UTC 시각입니다."
    )
    failedCount: int | None = Field(
        default=None, description="전체 삭제에서 일부만 실패했을 때 남은 실패 건수입니다."
    )
    failedCountExact: bool | None = Field(
        default=None, description="실패 건수가 정확한 값인지 나타냅니다. false이면 최소 건수입니다."
    )


class ErrorResponse(BaseModel):
    error: ErrorDetail


def error_response(error: ApiError, request_id: str | None) -> JSONResponse:
    detail = {
        "code": error.code,
        "message": error.message,
        "requestId": request_id,
        "retryable": error.retryable,
    }
    headers = {}
    if error.reset_at is not None:
        detail["resetAt"] = error.reset_at.isoformat()
        delay = (error.reset_at - datetime.now(UTC)).total_seconds()
        headers["Retry-After"] = str(max(1, ceil(delay)))
    if error.failed_count is not None:
        detail["failedCount"] = error.failed_count
    if error.failed_count_exact is not None:
        detail["failedCountExact"] = error.failed_count_exact
    return JSONResponse({"error": detail}, status_code=error.status, headers=headers)
