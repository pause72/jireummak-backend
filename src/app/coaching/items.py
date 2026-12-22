"""기존 앱과 DB 설계의 구매 상태·원 단위 금액을 같은 기준으로 읽는다."""

from math import isfinite


def purchase_state(item: dict) -> tuple[str | None, str | None]:
    status = item.get("status")
    decision = item.get("decision")
    if not any(key in item for key in ("startedAt", "expiresAt", "decision", "extendedCount")):
        # cancelled가 '참기 성공'이고 passed는 시간 만료다. 만료를 절약으로 세지 않는다.
        legacy = {
            "purchased": ("decided", "purchased"),
            "cancelled": ("decided", "skipped"),
            "passed": ("expired", None),
        }
        if status in legacy:
            return legacy[status]
    return status, decision if decision in ("purchased", "skipped") else None


def won_amount(value: object) -> int | None:
    """정수 값 double은 보존하고 소수·비유한 값·bool·범위 밖 값은 사용하지 않는다."""
    if type(value) not in (int, float) or not 0 <= value <= 10**12:
        return None
    if isinstance(value, float) and (not isfinite(value) or not value.is_integer()):
        return None
    return int(value)
