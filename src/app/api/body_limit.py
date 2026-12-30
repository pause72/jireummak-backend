"""JSON 파싱·인증 전에 실제 수신한 HTTP 본문 바이트를 제한한다."""

from app.api.dependencies import request_id_value
from app.api.error_responses import error_response
from app.core.config import get_settings
from app.core.errors import ApiError


class RequestBodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = get_settings().api_max_body_bytes
        headers = scope.get("headers", [])

        async def reject():
            raw_key = dict(headers).get(b"x-request-id", b"").decode("latin1")
            await error_response(
                ApiError(413, "PAYLOAD_TOO_LARGE", "요청 본문이 허용된 크기를 초과했습니다."),
                request_id_value(raw_key),
            )(scope, receive, send)

        for name, value in headers:
            # 숫자로 된 길이만 조기 거절에 사용한다. 잘못된 값은 실제 수신량으로 검사한다.
            # 매우 긴 숫자도 int() 변환 제한·과도한 계산에 들어가지 않게 처리한다.
            length = value.strip().lstrip(b"0") or b"0"
            if name == b"content-length" and length.isdigit():
                if len(length) > 20 or int(length) > limit:
                    return await reject()

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > limit:
                # 초과 chunk를 복사·JSON 파싱하지 않으며 하위 앱도 실행하지 않는다.
                return await reject()
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)
