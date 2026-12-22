"""API와 Firestore가 공유하는 AI 코칭 스키마."""

import re
from datetime import datetime
from typing import Annotated, Literal
from unicodedata import normalize

from pydantic import UUID4, BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "1.0"
Agent = Literal["reflection", "alternative", "decision_habit"]
Provider = Literal["openai", "claude", "rule"]
AdviceType = Literal["coaching", "reflection", "insight", "question_recommendation"]
FeedbackRating = Literal["helpful", "not_helpful"]
FeedbackResult = Literal["created", "updated"]
FallbackReason = Literal[
    "jev_routing_failed",
    "openai_timeout",
    "openai_unavailable",
    "openai_schema_invalid",
    "claude_unavailable",
    "output_guardrail_failed",
    "rule_response",
]
DocumentId = Annotated[str, Field(min_length=1, max_length=500, pattern=r"^[^/]+$")]
ShortText = Annotated[str, Field(min_length=1, max_length=200)]
AdviceList = Annotated[list[ShortText], Field(max_length=5)]


class AdviceRequest(BaseModel):
    """구매 코칭 요청 본문."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "adviceType": "coaching",
                    "wishItemId": "wish-001",
                    "userMessage": "출퇴근할 때 쓸 헤드폰인데 지금 사도 괜찮을까요?",
                }
            ]
        },
    )
    adviceType: AdviceType = Field(
        description=(
            "coaching 구매 코칭, reflection 결정 회고, "
            "insight 소비 분석, question_recommendation 추천 질문"
        )
    )
    wishItemId: DocumentId | None = Field(
        default=None,
        description="내 구매 항목의 Firestore 문서 ID. 코칭·회고 시 필수입니다.",
    )
    userMessage: Annotated[str, Field(min_length=1, max_length=2000)] | None = Field(
        default=None,
        description="구매 관련 질문. 코칭 시 필수이며 최대 2,000자입니다.",
    )

    @field_validator("wishItemId")
    @classmethod
    def validate_document_id(cls, value: str | None) -> str | None:
        # Admin SDK가 경로를 구성하므로 Firestore에서 예약한 문서 ID도 거절한다.
        if value is not None and (
            value in {".", ".."} or re.fullmatch(r"__.*__", value) or not value.strip()
        ):
            raise ValueError("Invalid Firestore document ID")
        return value

    @field_validator("userMessage", mode="before")
    @classmethod
    def normalize_message(cls, value: object) -> object:
        # 정규화된 질문으로 길이 검증과 멱등성 비교를 모두 수행한다.
        return normalize("NFC", value.strip()) if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_context(self) -> "AdviceRequest":
        if self.adviceType in {"coaching", "reflection"} and self.wishItemId is None:
            raise ValueError("wishItemId is required")
        if self.adviceType == "coaching" and self.userMessage is None:
            raise ValueError("userMessage is required")
        return self


class Advice(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    summary: str = Field(min_length=1, max_length=500, description="현재 구매 상황 요약입니다.")
    questions: AdviceList = Field(description="사용자가 스스로 판단할 때 참고할 질문입니다.")
    buyReasons: AdviceList = Field(description="구매를 고려해 볼 수 있는 이유입니다.")
    resistReasons: AdviceList = Field(description="구매를 보류하거나 다시 확인할 이유입니다.")
    action: str = Field(min_length=1, max_length=500, description="다음에 해볼 행동 제안입니다.")


class UsageSummary(BaseModel):
    dailyRemaining: int | None = Field(
        description="오늘 남은 내부 한도입니다. 비활성 시 null입니다."
    )
    monthlyRemaining: int | None = Field(
        description="이달 남은 내부 한도입니다. 비활성 시 null입니다."
    )
    dailyResetAt: datetime = Field(description="서울 기준 다음 자정을 UTC로 표시합니다.")
    monthlyResetAt: datetime = Field(description="서울 기준 다음 달 1일 자정을 UTC로 표시합니다.")


class AdviceResponse(Advice):
    requestId: str = Field(description="이 요청에서 사용한 X-Request-Id입니다.")
    adviceId: str = Field(description="답변 문서 ID. 개별 삭제 시 사용합니다.")
    adviceType: AdviceType = Field(description="요청한 코칭 종류입니다.")
    status: Literal["completed"] = Field(
        default="completed", description="답변이 저장된 상태입니다."
    )
    agent: Agent = Field(description="담당 코칭 역할입니다.")
    provider: Provider = Field(description="답변 제공자. rule은 서버 기본 답변입니다.")
    modelFallbackUsed: bool = Field(description="Claude 또는 기본 답변으로 전환했는지 나타냅니다.")
    routingFallbackUsed: bool = Field(
        description="Jev 대신 서버 규칙으로 역할을 골랐는지 나타냅니다."
    )
    fallbackReasons: list[FallbackReason] = Field(
        description="기본 제공 경로를 바꾼 사유 목록입니다."
    )
    usage: UsageSummary = Field(description="이 응답 저장 시점의 사용량 요약입니다.")
    usageCharged: bool = Field(
        description="저장된 모델 응답으로 내부 사용량이 차감되었는지 나타냅니다."
    )
    createdAt: datetime = Field(description="원래 요청을 서버가 접수한 UTC 시각입니다.")


class ConsentRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {"status": "granted", "policyVersion": "1.0"},
                {"status": "revoked"},
            ]
        },
    )
    status: Literal["granted", "revoked"] = Field(
        description="granted는 AI 사용 동의, revoked는 기존 동의 철회입니다."
    )
    policyVersion: str | None = Field(
        default=None,
        min_length=1,
        max_length=32,
        description="동의 시 필요한 서버 정책 버전입니다. 예: 1.0",
    )


class ConsentResponse(BaseModel):
    requestId: str = Field(description="이 동의 변경 요청의 X-Request-Id입니다.")
    status: Literal["granted", "revoked"] = Field(description="저장된 동의 상태입니다.")
    policyVersion: str = Field(description="서버에 저장된 AI 정책 버전입니다.")
    agreedAt: datetime | None = Field(
        description="최근 동의 시각입니다. 동의 이력이 없으면 null입니다."
    )
    grantedAt: datetime | None = Field(
        deprecated=True, description="기존 앱 호환 필드입니다. agreedAt을 사용하세요."
    )
    revokedAt: datetime | None = Field(
        description="최근 철회 시각입니다. 철회 이력이 없으면 null입니다."
    )


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "adviceId": "550e8400-e29b-41d4-a716-446655440000",
                    "rating": "helpful",
                    "comment": "대안을 생각하는 데 도움이 됐어요.",
                }
            ]
        },
    )

    adviceId: UUID4 = Field(description="평가할 코칭 답변의 ID입니다.")
    rating: FeedbackRating = Field(description="도움이 됐으면 helpful, 아니면 not_helpful입니다.")
    comment: str | None = Field(default=None, max_length=500, description="선택 의견 (최대 500자)")

    @field_validator("comment", mode="before")
    @classmethod
    def normalize_comment(cls, value: object) -> object:
        # 길이와 요청 해시는 앞뒤 공백을 제거하고 NFC로 정규화한 의견을 기준으로 계산한다.
        return normalize("NFC", value.strip()) if isinstance(value, str) else value


class FeedbackResponse(BaseModel):
    requestId: str = Field(description="피드백 요청의 X-Request-Id입니다.")
    feedbackId: str = Field(description="저장된 피드백 문서 ID입니다.")
    adviceId: str = Field(description="피드백 대상 답변 ID입니다.")
    result: FeedbackResult = Field(
        description="최초 저장은 created, 기존 평가 갱신은 updated입니다."
    )
    saved: Literal[True] = True
