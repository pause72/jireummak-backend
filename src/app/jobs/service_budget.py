"""월간 공용 예산 한도를 관리자 자격 증명으로 명시적으로 변경하는 CLI."""

import argparse
from decimal import Decimal, InvalidOperation

from app.coaching.agents.runtime import ProviderUnavailable
from app.coaching.budget import ServiceBudget, limit_micros


def usd(value: str) -> Decimal:
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < Decimal("0.000001"):
            raise ValueError
        if amount > Decimal(2**63 - 1) / 1_000_000:
            raise ValueError
        return amount
    except (InvalidOperation, ValueError, OverflowError) as error:
        raise argparse.ArgumentTypeError(
            "USD 한도는 0.000001 이상인 유한한 금액이어야 합니다."
        ) from error


def main():
    parser = argparse.ArgumentParser(description="현재 한도를 확인한 후 공용 AI 월간 예산 변경")
    parser.add_argument("--period", required=True, help="서울 기준 예산 월: YYYY-MM")
    parser.add_argument("--expected-limit-usd", required=True, type=usd)
    parser.add_argument("--limit-usd", required=True, type=usd)
    args = parser.parse_args()
    try:
        ServiceBudget().change_limit(
            args.period,
            expected_limit=limit_micros(args.expected_limit_usd),
            new_limit=limit_micros(args.limit_usd),
        )
    except (ValueError, ProviderUnavailable) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
