"""요청 본체와 같은 태스크에서 마감·취소를 적용하는 ASGI 미들웨어."""

import asyncio
import logging

from app.api.dependencies import request_id_value
from app.api.error_responses import error_response
from app.core.deadline import Deadline, current_deadline
from app.core.errors import ApiError

logger = logging.getLogger(__name__)
ADVICE_TIMEOUT_SECONDS = 25


class RequestSafetyMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        deadline = None
        if scope["method"] == "POST" and scope["path"] == "/v1/agent/advice":
            deadline = Deadline(ADVICE_TIMEOUT_SECONDS)
        token = current_deadline.set(deadline)
        key = request_id_value(dict(scope["headers"]).get(b"x-request-id", b"").decode("latin1"))
        started = False

        async def send_response(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            async with asyncio.timeout(ADVICE_TIMEOUT_SECONDS if deadline else None):
                await self.app(scope, receive, send_response)
        except TimeoutError:
            if deadline is not None:
                deadline.cancelled.set()
            if not started:
                await error_response(
                    ApiError(
                        504, "PROVIDER_TIMEOUT", "AI 처리 시간이 초과되었습니다.", retryable=True
                    ),
                    key,
                )(scope, receive, send)
        except Exception as error:
            logger.error(
                "Unexpected request error request_id=%s type=%s", key, type(error).__name__
            )
            if started:
                raise
            await error_response(
                ApiError(500, "INTERNAL_ERROR", "요청을 처리하지 못했습니다."), key
            )(scope, receive, send)
        finally:
            try:
                if deadline is not None and deadline.expired and deadline.cleanup is not None:
                    deadline.cancelled.set()
                    # 응답 후 상태·예약만 정리한다. 정리 실패는 기존 lease 복구로 처리한다.
                    try:
                        await asyncio.wait_for(asyncio.to_thread(deadline.cleanup), timeout=3)
                    except Exception as error:
                        logger.warning(
                            "Timeout cleanup failed request_id=%s type=%s",
                            key,
                            type(error).__name__,
                        )
            finally:
                current_deadline.reset(token)
