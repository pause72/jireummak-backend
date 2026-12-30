"""요청 유형에 맞는 사용자 구매 맥락을 트랜잭션 안에서 검증한다."""

import json
from collections import Counter
from datetime import datetime, timedelta
from unicodedata import normalize

from app.coaching.agents.guardrails import allowed_context, allowed_input, mask_private
from app.coaching.contracts import AdviceRequest
from app.coaching.items import purchase_state, won_amount
from app.core.errors import ApiError

HISTORY_LIMIT = 100
# 외부 전송 길이와 별개인 저장 문자열의 처리 상한이다. 원문을 먼저 잘라 검사하면
# 끝의 위험 지시나 개인정보 조각을 놓치므로 초과 값은 거절하거나 이력에서 제외한다.
MAX_CONTEXT_TEXT_CHARS = 16_384


def _context_text(value: str, *, skip_oversized: bool = False) -> str | None:
    # trim·NFC에도 비용이 들므로 원본 문자 수를 먼저 확인한다. 오류에 원문은 넣지 않는다.
    if len(value) > MAX_CONTEXT_TEXT_CHARS:
        if skip_oversized:
            return None
        raise ApiError(
            422, "INVALID_INPUT", "구매 항목의 텍스트가 너무 깁니다. 내용을 줄여 주세요."
        )
    return normalize("NFC", value.strip())


def expiry(data: dict) -> datetime | None:
    if "expiresAt" in data:
        return data["expiresAt"] if isinstance(data["expiresAt"], datetime) else None
    # 이전 앱은 expiresAt 없이 createdAt부터 72시간을 계산한다.
    created = data.get("createdAt")
    return created + timedelta(hours=72) if isinstance(created, datetime) else None


def item_context(item: dict) -> dict:
    context = {}
    for key, limit in (("name", 120), ("category", 100), ("reason", 1000)):
        if isinstance(item.get(key), str):
            value = _context_text(item[key])
            if not allowed_context(value):
                raise ApiError(422, "GUARDRAIL_BLOCKED", "구매를 고민하는 내용만 입력해 주세요.")
            # 절단 전에 마스킹해 길이 경계에서 잘린 개인정보 조각도 외부로 보내지 않는다.
            context[key] = mask_private(value)[:limit]
    price = won_amount(item.get("price"))
    if price is not None:
        context["price"] = price
    return context


def decision_context(item: dict, *, skip_unsafe: bool = False) -> str:
    """결정 사유와 보완 목록을 검증·마스킹해 기존 reason 맥락에 포함한다."""
    parts = []
    for key in ("decisionReason", "buyReasons", "resistReasons"):
        value = item.get(key)
        values = value[:5] if isinstance(value, list) else [value]
        for text in values:
            if isinstance(text, str):
                text = _context_text(text, skip_oversized=skip_unsafe)
                if not text:
                    continue
                if not allowed_context(text):
                    if skip_unsafe:
                        # 과거 한 문구 때문에 현재 인사이트 전체가 실패하지 않게 한다.
                        continue
                    raise ApiError(422, "GUARDRAIL_BLOCKED", "구매에 관한 내용을 입력해 주세요.")
                parts.append(f"{key}={mask_private(text)[:200]}")
    return "\n".join(parts)


def active_context(user, tx, request: AdviceRequest, now: datetime) -> dict:
    """소유권과 상태를 확인하고 식별자·원문 이력 없는 모델 입력을 만든다."""
    context = {
        "adviceType": request.adviceType,
        "userMessage": mask_private(request.userMessage or ""),
    }
    if request.wishItemId is not None:
        item = (
            user.collection("wishItems")
            .document(request.wishItemId)
            .get(transaction=tx, timeout=3)
            .to_dict()
        )
        if item is None:
            raise ApiError(404, "WISH_ITEM_NOT_FOUND", "구매 항목을 찾을 수 없습니다.")
        ends = expiry(item)
        status, decision = purchase_state(item)
        waiting = status == "waiting" and ends is not None and ends > now
        finished = status in {"decided", "expired"} or (
            status == "waiting" and ends is not None and ends <= now
        )
        if (request.adviceType in {"coaching", "question_recommendation"} and not waiting) or (
            request.adviceType == "reflection" and not finished
        ):
            raise ApiError(409, "WISH_ITEM_NOT_ACTIVE", "요청 유형에 맞는 구매 상태가 아닙니다.")
        context.update(item_context(item))
        if request.adviceType == "reflection":
            # 이전 문서는 결정 사유가 없을 수 있다. 존재하는 허용 필드만 사용한다.
            outcome = decision or "undecided"
            context["reason"] = (
                f"{context.get('reason', '')}\n결정 결과={outcome}\n{decision_context(item)}"
            ).strip()

    if request.adviceType in {"insight", "question_recommendation"}:
        # 전체 이력을 전송하지 않고 최근 최대 100건의 카테고리·결정 집계만 사용한다.
        records = list(
            user.collection("wishItems")
            .order_by("createdAt", direction="DESCENDING")
            .limit(HISTORY_LIMIT)
            .stream(transaction=tx, timeout=3)
        )
        if not records and request.wishItemId is None:
            raise ApiError(404, "CONTEXT_NOT_FOUND", "분석할 구매 기록이 없습니다.")
        decisions = Counter()
        categories = Counter()
        waiting_categories = Counter()
        amounts = {"purchased": 0, "skipped": 0, "waiting": 0}
        decision_reasons = []
        for snapshot in records:
            record = snapshot.to_dict()
            status, decision = purchase_state(record)
            price = won_amount(record.get("price"))
            if status == "decided" and decision is not None:
                decisions[decision] += 1
                if price is not None:
                    amounts[decision] += price
                if len(decision_reasons) < 5:
                    reason = decision_context(record, skip_unsafe=True)
                    if reason:
                        decision_reasons.append(reason)
            ends = expiry(record)
            waiting = status == "waiting" and ends is not None and ends > now
            if waiting and price is not None:
                amounts["waiting"] += price
            category = record.get("category")
            if isinstance(category, str):
                category = _context_text(category, skip_oversized=True)
                if category and allowed_context(category):
                    category = mask_private(category)[:100]
                    categories[category] += 1
                    if waiting:
                        waiting_categories[category] += 1
        summary = {
            "sampleSize": len(records),
            "limit": HISTORY_LIMIT,
            "decisions": dict(decisions),
            "categories": dict(categories.most_common(10)),
            "waitingCategories": dict(waiting_categories.most_common(10)),
            "amounts": amounts,
            "decisionReasons": decision_reasons,
        }
        if request.adviceType == "question_recommendation":
            # 모델 완료 응답만 사용한다. 이전 질문은 중복을 줄이기 위한 최소 맥락이다.
            recent = (
                user.collection("aiCoaching")
                .order_by("createdAt", direction="DESCENDING")
                .limit(20)
                .stream(transaction=tx, timeout=3)
            )
            questions = []
            for snapshot in recent:
                data = snapshot.to_dict()
                if data.get("status") != "completed" or data.get("provider") not in {
                    "openai",
                    "claude",
                }:
                    continue
                for question in (data.get("advice") or {}).get("questions", [])[:5]:
                    if isinstance(question, str):
                        question = _context_text(question, skip_oversized=True)
                        if question and allowed_input(question):
                            questions.append(mask_private(question)[:200])
                if len(questions) >= 5:
                    break
            summary["recentQuestions"] = questions[:5]
        context["reason"] = (
            f"{context.get('reason', '')}\n최근 기록 집계={json.dumps(summary, ensure_ascii=False)}"
        ).strip()
    return context
