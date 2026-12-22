"""제공자별 장애 차단과 원문 없는 호출 계측. 차단 상태는 서버 프로세스별이다."""

import asyncio
import logging
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock
from time import monotonic

from app.core.config import get_settings

logger = logging.getLogger(__name__)
calls: ContextVar[list | None] = ContextVar("provider_calls", default=None)
current_call: ContextVar[dict | None] = ContextVar("current_provider_call", default=None)


class ProviderUnavailable(Exception):
    """키 누락 또는 열린 장애 차단기로 제공자를 호출할 수 없음."""


@dataclass
class Circuit:
    failures: int = 0
    opened_until: float = 0
    probing: bool = False
    generation: int = 0


class CircuitBreaker:
    def __init__(self):
        self.states: dict[tuple, Circuit] = {}
        self.lock = Lock()

    def acquire(self, key: tuple) -> int:
        with self.lock:
            state = self.states.setdefault(key, Circuit())
            if state.probing or state.opened_until > monotonic():
                raise ProviderUnavailable
            if state.opened_until:
                state.probing = True
                state.generation += 1
            return state.generation

    def settle(self, key: tuple, generation: int, *, failed: bool):
        with self.lock:
            state = self.states[key]
            # 차단 이전에 시작한 요청이 뒤늦게 끝나도 새 복구 판단을 덮지 않는다.
            if state.generation != generation:
                return
            was_probe = state.probing
            state.probing = False
            state.failures = state.failures + 1 if failed else 0
            settings = get_settings()
            if failed and (was_probe or state.failures >= settings.ai_circuit_failures):
                state.opened_until = monotonic() + settings.ai_circuit_cooldown_seconds
                state.generation += 1
            else:
                state.opened_until = 0


breaker = CircuitBreaker()


def record_tokens(tokens_in: int | None, tokens_out: int | None):
    record = current_call.get()
    if record is not None:
        record.update(
            tokenInput=tokens_in,
            tokenOutput=tokens_out,
            tokensKnown=tokens_in is not None and tokens_out is not None,
        )


async def invoke(provider: str, model: str, callback, *args):
    """응답 검증 실패에도 관측한 토큰 수를 보존하고 장애는 폴백에 전달한다."""
    record = {
        "provider": provider,
        "model": model,
        "outcome": "skipped",
        "tokenInput": None,
        "tokenOutput": None,
        "tokensKnown": False,
    }
    started = monotonic()
    token = current_call.set(record)
    key = (provider, model)
    try:
        generation = breaker.acquire(key)
        try:
            value = await callback(*args)
        except ProviderUnavailable:
            breaker.settle(key, generation, failed=False)
            raise
        except (Exception, asyncio.CancelledError):
            record["outcome"] = "failed"
            breaker.settle(key, generation, failed=True)
            raise
        record["outcome"] = "succeeded"
        if isinstance(value, tuple) and len(value) == 4:
            record_tokens(value[2], value[3])
        breaker.settle(key, generation, failed=False)
        return value
    finally:
        record["durationMs"] = round((monotonic() - started) * 1000)
        prices = get_settings().ai_provider_prices.get(f"{provider}:{model}")
        record["estimatedCostUsd"] = None
        if (
            prices is not None
            and record["outcome"] != "skipped"
            and (
                record["tokensKnown"] or not (prices.input_per_million or prices.output_per_million)
            )
        ):
            record["estimatedCostUsd"] = round(
                prices.per_call_usd
                + (record["tokenInput"] or 0) * prices.input_per_million / 1_000_000
                + (record["tokenOutput"] or 0) * prices.output_per_million / 1_000_000,
                10,
            )
        current_call.reset(token)
        if calls.get() is not None:
            calls.get().append(record)
        # 원문·UID·인증 값 없이 관측치를 남긴다. 비용은 명시된 단가가 있을 때만 계산한다.
        logger.info("AI provider call %s", record)
