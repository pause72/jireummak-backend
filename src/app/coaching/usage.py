"""일·월 사용량의 예약, 성공 차감, 해제를 같은 트랜잭션에서 계산한다."""

from calendar import monthrange
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.coaching.contracts import UsageSummary
from app.core.config import get_settings
from app.core.errors import ApiError

SEOUL = ZoneInfo("Asia/Seoul")


def periods(now: datetime) -> list[tuple[str, str, datetime]]:
    midnight = now.astimezone(SEOUL).replace(hour=0, minute=0, second=0, microsecond=0)
    month = midnight.replace(day=1)
    next_month = month + timedelta(days=monthrange(month.year, month.month)[1])
    return [
        (midnight.date().isoformat(), "day", (midnight + timedelta(days=1)).astimezone(UTC)),
        (month.strftime("%Y-%m"), "month", next_month.astimezone(UTC)),
    ]


def retention_end(reset_at: datetime) -> datetime:
    # 13개월은 고정 일수 대신 서울 달력 기준으로 계산한다.
    local = reset_at.astimezone(SEOUL)
    year, month = divmod(local.year * 12 + local.month - 1 + 13, 12)
    month += 1
    return local.replace(
        year=year,
        month=month,
        day=min(local.day, monthrange(year, month)[1]),
    ).astimezone(UTC)


def read_usage(tx, user, ids: list[str]) -> list:
    refs = [user.collection("usage").document(period_id) for period_id in ids]
    return [ref.get(transaction=tx, timeout=3) for ref in refs]


def reserve(tx, user, now: datetime) -> list[str]:
    settings = get_settings()
    definitions = periods(now)
    ids = [period_id for period_id, _, _ in definitions]
    entries = read_usage(tx, user, ids)
    limits = (settings.ai_daily_limit, settings.ai_monthly_limit)
    # Firestore는 트랜잭션에서 쓰기 이후의 읽기를 허용하지 않는다. 두 한도를 먼저 검사한다.
    for snapshot, (_, _, reset_at), limit in zip(entries, definitions, limits, strict=True):
        data = snapshot.to_dict() or {}
        if settings.ai_quota_enabled and (
            data.get("successCount", 0) + data.get("reservationCount", 0) >= limit
        ):
            error = ApiError(429, "QUOTA_EXCEEDED", "AI 내부 안전 한도에 도달했습니다.")
            error.reset_at = reset_at
            raise error

    for snapshot, (period_id, kind, reset_at) in zip(entries, definitions, strict=True):
        data = snapshot.to_dict() or {}
        tx.set(
            snapshot.reference,
            {
                "documentId": period_id,
                "uid": user.id,
                "periodId": period_id,
                "periodType": kind,
                "timezone": "Asia/Seoul",
                "reservationCount": data.get("reservationCount", 0) + 1,
                "requestCount": data.get("requestCount", 0) + 1,
                "successCount": data.get("successCount", 0),
                "routingFallbackCount": data.get("routingFallbackCount", 0),
                "modelFallbackCount": data.get("modelFallbackCount", 0),
                "updatedAt": now,
                "resetAt": reset_at,
                "retentionExpiresAt": retention_end(reset_at),
            },
            merge=True,
        )
    return ids


def settle(tx, entries: list, now: datetime, *, generated=None) -> UsageSummary | None:
    if not entries:
        return None

    # 요청이 자정을 넘겨도 선점한 기간 문서에서 예약을 정산한다.
    charged = generated is not None and generated.provider != "rule"
    remaining = []
    resets = []
    settings = get_settings()
    limits = (settings.ai_daily_limit, settings.ai_monthly_limit)
    for snapshot, limit in zip(entries, limits, strict=True):
        data = snapshot.to_dict() or {}
        if not data or data["reservationCount"] < 1:
            raise ApiError(
                503, "STORAGE_UNAVAILABLE", "사용량을 정산할 수 없습니다.", retryable=True
            )
        reservations = data["reservationCount"] - 1
        successes = data["successCount"] + int(charged)
        updates = {
            "documentId": snapshot.id,
            "reservationCount": reservations,
            "successCount": successes,
            "updatedAt": now,
        }
        if generated is not None:
            updates.update(
                {
                    "routingFallbackCount": data.get("routingFallbackCount", 0)
                    + int("jev_routing_failed" in generated.reasons),
                    "modelFallbackCount": data.get("modelFallbackCount", 0)
                    + int(generated.provider != "openai"),
                    "tokenInput": data.get("tokenInput", 0) + (generated.token_input or 0),
                    "tokenOutput": data.get("tokenOutput", 0) + (generated.token_output or 0),
                }
            )
        tx.update(snapshot.reference, updates)
        remaining.append(
            max(0, limit - successes - reservations) if settings.ai_quota_enabled else None
        )
        resets.append(data["resetAt"])
    return UsageSummary(
        dailyRemaining=remaining[0],
        monthlyRemaining=remaining[1],
        dailyResetAt=resets[0],
        monthlyResetAt=resets[1],
    )


def current_summary(current_entries: list, settled_entries: list, now: datetime, *, generated):
    """원래 기간의 예약을 정산한 뒤 완료 시점의 현재 한도를 표시한다."""
    settings = get_settings()
    settled_ids = {entry.id for entry in settled_entries}
    remaining = []
    definitions = periods(now)
    for snapshot, limit in zip(
        current_entries, (settings.ai_daily_limit, settings.ai_monthly_limit), strict=True
    ):
        data = snapshot.to_dict() or {}
        reservations = data.get("reservationCount", 0)
        successes = data.get("successCount", 0)
        if snapshot.id in settled_ids:
            reservations -= 1
            successes += int(generated.provider != "rule")
        remaining.append(
            max(0, limit - successes - reservations) if settings.ai_quota_enabled else None
        )
    return UsageSummary(
        dailyRemaining=remaining[0],
        monthlyRemaining=remaining[1],
        dailyResetAt=definitions[0][2],
        monthlyResetAt=definitions[1][2],
    )
