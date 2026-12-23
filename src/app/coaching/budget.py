"""외부 AI 호출의 보수적 비용을 월간 서비스 예산에 원자적으로 반영한다.

실제 청구액의 사후 합계 대신 호출 전 상한 추정액을 소비한다. 실패·취소·프로세스 종료 시에도
환급하지 않아 응답 유실을 이용한 예산 초과를 막는다. 사용자 usage와 AI 기록은 변경하지 않는다.
"""

import json
import logging
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from firebase_admin import firestore
from google.api_core.exceptions import Aborted, GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from starlette.concurrency import run_in_threadpool

from app.coaching.agents import runtime
from app.coaching.usage import periods, retention_end
from app.core.config import Settings, get_settings
from app.core.deadline import check_deadline
from app.infrastructure.firebase import firestore_client

logger = logging.getLogger(__name__)
MICROS_PER_USD = 1_000_000
# payload에 포함하지 않은 SDK 메시지 포맷·도구 스키마 포장 등에 대한 입력 토큰 여유다.
INPUT_TOKEN_MARGIN = 8192


def micros(value: float | Decimal) -> int:
    """잔액 비교에서 부동소수점 반올림으로 비용을 누락하지 않도록 올림한다."""
    return int((Decimal(str(value)) * MICROS_PER_USD).to_integral_value(rounding=ROUND_CEILING))


def limit_micros(value: float) -> int:
    # 한도는 내림해 마이크로달러보다 작은 소수 때문에 설정 금액을 초과하지 않는다.
    return int((Decimal(str(value)) * MICROS_PER_USD).to_integral_value(rounding=ROUND_FLOOR))


def call_allowance(settings: Settings, provider: str, model: str, payload: dict) -> int:
    price = settings.ai_provider_prices.get(f"{provider}:{model}")
    if price is None:
        raise runtime.ProviderUnavailable("budget_price_missing")
    # Jev는 출력 토큰 제한을 전송하지 않는다. 호출당 고정 단가가 있을 때만 예산화한다.
    if provider == "jev" and (price.input_per_million or price.output_per_million):
        raise runtime.ProviderUnavailable("budget_jev_flat_price_required")
    # 승인한 실제 요청 payload의 UTF-8 바이트를 보수적인 입력 토큰 대용값으로 쓴다.
    # 요금·토크나이저·추가 과금 변경 시 운영자가 단가와 이 추정 정책을 함께 재검증해야 한다.
    max_input = len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) + INPUT_TOKEN_MARGIN
    amount = (
        Decimal(str(price.per_call_usd))
        + Decimal(max_input) * Decimal(str(price.input_per_million)) / MICROS_PER_USD
        + Decimal(settings.ai_max_output_tokens)
        * Decimal(str(price.output_per_million))
        / MICROS_PER_USD
    )
    if amount <= 0:
        raise runtime.ProviderUnavailable("budget_price_missing")
    return micros(amount)


class ServiceBudget:
    def __init__(self):
        self.db = firestore_client()

    def consume(self, amount: int, limit: int) -> str:
        def consume(tx):
            check_deadline()
            now = datetime.now(UTC)
            period, _, reset_at = periods(now)[1]
            ref = self.db.collection("aiServiceBudgets").document(period)
            previous = ref.get(transaction=tx, timeout=3).to_dict() or {}
            allocated = previous.get("allocatedMicros", 0)
            if allocated + amount > limit:
                raise runtime.ProviderUnavailable("budget_exhausted")
            tx.set(
                ref,
                {
                    "periodId": period,
                    "timezone": "Asia/Seoul",
                    "currency": "USD",
                    "limitMicros": limit,
                    "allocatedMicros": allocated + amount,
                    "callCount": previous.get("callCount", 0) + 1,
                    "updatedAt": now,
                    "resetAt": reset_at,
                    "retentionExpiresAt": retention_end(reset_at),
                },
            )
            check_deadline()
            return period

        try:
            return firestore.transactional(consume)(self.db.transaction(max_attempts=3))
        except ValueError as error:
            if not isinstance(error.__cause__, Aborted):
                raise
            raise runtime.ProviderUnavailable("budget_storage_unavailable") from error


async def authorize_call(provider: str, model: str, payload: dict) -> None:
    """네트워크 호출 바로 전에 사용한다. 예산 원장 장애도 외부 호출을 허용하지 않는다."""
    settings = get_settings()
    if not settings.ai_service_budget_enabled:
        return
    try:
        amount = call_allowance(settings, provider, model, payload)
        period = await run_in_threadpool(
            lambda: ServiceBudget().consume(
                amount, limit_micros(settings.ai_service_monthly_budget_usd)
            )
        )
    except (GoogleAPIError, GoogleAuthError) as error:
        logger.warning("AI service budget unavailable provider=%s", provider)
        raise runtime.ProviderUnavailable("budget_storage_unavailable") from error
    except runtime.ProviderUnavailable as error:
        # 이 모듈에서 정한 코드만 기록하고 SDK 예외 원문이나 요청 데이터는 남기지 않는다.
        reason = error.args[0] if error.args else "budget_unavailable"
        if reason not in {
            "budget_price_missing",
            "budget_jev_flat_price_required",
            "budget_exhausted",
            "budget_storage_unavailable",
        }:
            reason = "budget_unavailable"
        record = runtime.current_call.get()
        if record is not None:
            record["budgetDeniedReason"] = reason
        logger.info("AI service budget skipped provider=%s reason=%s", provider, reason)
        raise
    record = runtime.current_call.get()
    if record is not None:
        record.update(budgetPeriod=period, budgetAllocatedMicros=amount)
