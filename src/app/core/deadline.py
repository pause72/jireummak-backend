"""비동기 요청과 Firestore 작업 스레드가 공유하는 요청 마감 상태."""

from collections.abc import Callable
from contextvars import ContextVar
from threading import Event
from time import monotonic

from app.core.errors import ApiError


class Deadline:
    def __init__(self, seconds: float):
        self.expires_at = monotonic() + seconds
        self.cancelled = Event()
        self.cleanup: Callable[[], object] | None = None

    @property
    def expired(self) -> bool:
        return self.cancelled.is_set() or monotonic() >= self.expires_at

    def check(self):
        if self.expired:
            raise ApiError(
                504, "PROVIDER_TIMEOUT", "AI 처리 시간이 초과되었습니다.", retryable=True
            )


current_deadline: ContextVar[Deadline | None] = ContextVar("request_deadline", default=None)


def check_deadline():
    deadline = current_deadline.get()
    if deadline is not None:
        deadline.check()
