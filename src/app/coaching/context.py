"""요청 유형에 맞는 사용자 구매 맥락을 트랜잭션 안에서 검증한다."""

import json
from collections import Counter
from datetime import datetime, timedelta

from app.coaching.agents.guardrails import allowed_input, mask_private
from app.coaching.contracts import AdviceRequest
from app.core.errors import ApiError

HISTORY_LIMIT = 100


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
            value = item[key][:limit]
            if not allowed_input(value):
                raise ApiError(422, "GUARDRAIL_BLOCKED", "구매를 고민하는 내용만 입력해 주세요.")
            context[key] = mask_private(value)
    if type(item.get("price")) in (int, float) and 0 <= item["price"] <= 10**12:
        context["price"] = item["price"]
    return context


def decision_context(item: dict) -> str:
    """결정 사유와 보완 목록을 검증·마스킹해 기존 reason 맥락에 포함한다."""
    parts = []
    for key in ("decisionReason", "buyReasons", "resistReasons"):
        value = item.get(key)
        values = value[:5] if isinstance(value, list) else [value]
        for text in values:
            if isinstance(text, str) and text.strip():
                text = text.strip()[:200]
                if not allowed_input(text):
                    raise ApiError(422, "GUARDRAIL_BLOCKED", "구매에 관한 내용을 입력해 주세요.")
                parts.append(f"{key}={mask_private(text)}")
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
        waiting = item.get("status") == "waiting" and ends is not None and ends > now
        finished = item.get("status") in {"decided", "expired"} or (
            item.get("status") == "waiting" and ends is not None and ends <= now
        )
        if (request.adviceType in {"coaching", "question_recommendation"} and not waiting) or (
            request.adviceType == "reflection" and not finished
        ):
            raise ApiError(409, "WISH_ITEM_NOT_ACTIVE", "요청 유형에 맞는 구매 상태가 아닙니다.")
        context.update(item_context(item))
        if request.adviceType == "reflection":
            # 이전 문서는 결정 사유가 없을 수 있다. 존재하는 허용 필드만 사용한다.
            decision = item.get("decision")
            outcome = decision if decision in {"purchased", "skipped"} else "undecided"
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
            decision = record.get("decision")
            if record.get("status") == "decided" and decision in {"purchased", "skipped"}:
                decisions[decision] += 1
                price = record.get("price")
                if type(price) is int and 0 <= price <= 10**12:
                    amounts[decision] += price
                if len(decision_reasons) < 5:
                    reason = decision_context(record)
                    if reason:
                        decision_reasons.append(reason)
            ends = expiry(record)
            waiting = record.get("status") == "waiting" and ends is not None and ends > now
            if waiting:
                price = record.get("price")
                if type(price) is int and 0 <= price <= 10**12:
                    amounts["waiting"] += price
            category = record.get("category")
            if isinstance(category, str) and allowed_input(category):
                category = mask_private(category[:100])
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
                    if isinstance(question, str) and allowed_input(question):
                        questions.append(mask_private(question[:200]))
                if len(questions) >= 5:
                    break
            summary["recentQuestions"] = questions[:5]
        context["reason"] = (
            f"{context.get('reason', '')}\n최근 기록 집계={json.dumps(summary, ensure_ascii=False)}"
        ).strip()
    return context
