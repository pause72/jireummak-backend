"""제공자 단위 테스트와 공용 예산 통합 테스트의 격리 설정."""

import pytest


@pytest.fixture(autouse=True)
def isolate_service_budget(monkeypatch):
    # 예산 회귀 테스트는 명시적으로 다시 활성화하고 로컬 에뮬레이터에만 연결한다.
    monkeypatch.setenv("AI_SERVICE_BUDGET_ENABLED", "false")
