"""API와 코칭 처리에서 공유하는 오류 코드와 메타데이터."""

from datetime import datetime


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, *, retryable: bool = False):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable
        self.reset_at: datetime | None = None
        self.failed_count: int | None = None
        self.failed_count_exact: bool | None = None


def consent_required() -> ApiError:
    return ApiError(403, "CONSENT_REQUIRED", "현재 AI 정책에 동의해 주세요.")
