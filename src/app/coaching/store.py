"""사용자별 AI 기록의 선점과 정산을 관리하는 Firestore 저장소."""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

from firebase_admin import firestore
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.cloud.firestore_v1.base_query import FieldFilter

from app.coaching import usage
from app.coaching.agents.guardrails import allowed_input, mask_private
from app.coaching.contracts import SCHEMA_VERSION, AdviceRequest, AdviceResponse, ConsentRequest
from app.core.config import get_settings
from app.core.errors import ApiError, consent_required
from app.infrastructure.firebase import firestore_client

logger = logging.getLogger(__name__)
LEASE = timedelta(seconds=60)
RETENTION = timedelta(days=90)
MAX_RETRIES = 2


@dataclass(frozen=True)
class Claim:
    token: str
    context: dict


def expiry(data: dict) -> datetime | None:
    if "expiresAt" in data:
        return data["expiresAt"] if isinstance(data["expiresAt"], datetime) else None
    # 이전 Flutter 버전에는 expiresAt이 없다. 그 버전의 72시간 계산을 그대로 적용한다.
    created = data.get("createdAt")
    return created + timedelta(hours=72) if isinstance(created, datetime) else None


def active_context(user, tx, request: AdviceRequest, now: datetime) -> dict:
    wish = user.collection("wishItems").document(request.wishItemId)
    item = wish.get(transaction=tx, timeout=3).to_dict()
    if item is None:
        raise ApiError(404, "WISH_ITEM_NOT_FOUND", "구매 항목을 찾을 수 없습니다.")
    ends = expiry(item)
    if item.get("status") != "waiting" or ends is None or ends <= now:
        raise ApiError(409, "WISH_ITEM_NOT_ACTIVE", "보류 중인 항목에서 코칭을 요청해 주세요.")
    # 외부 제공자에게 UID, 문서 ID, 구매 기록 전체, 인증 정보는 전달하지 않는다.
    context = {"userMessage": mask_private(request.userMessage or "")}
    for key, limit in (("name", 120), ("category", 100), ("reason", 1000)):
        if isinstance(item.get(key), str):
            value = item[key][:limit]
            if not allowed_input(value):
                raise ApiError(422, "GUARDRAIL_BLOCKED", "구매를 고민하는 내용만 입력해 주세요.")
            context[key] = mask_private(value)
    if type(item.get("price")) in (int, float) and 0 <= item["price"] <= 10**12:
        context["price"] = item["price"]
    return context


def has_consent(data: dict) -> bool:
    consent = data.get("aiConsent") or {}
    return (
        consent.get("status") == "granted"
        and consent.get("policyVersion") == get_settings().ai_policy_version
    )


def timeout_error(retryable: bool = False) -> ApiError:
    return ApiError(
        504, "PROCESSING_TIMEOUT", "AI 처리 시간이 초과되었습니다.", retryable=retryable
    )


def cancelled_error() -> ApiError:
    return ApiError(409, "REQUEST_CANCELLED", "이미 취소되었거나 삭제된 요청입니다.")


class CoachingStore:
    def __init__(self, uid: str):
        self.db = firestore_client()
        self.user = self.db.collection("users").document(uid)
        self.coaching = self.user.collection("aiCoaching")
        self.feedback = self.user.collection("aiFeedback")
        # 운영 메타데이터는 별도 비공개 하위 컬렉션에 기록한다.
        self.operations = self.user.collection("aiOperations")

    def transaction(self, fn, *args):
        return firestore.transactional(fn)(self.db.transaction(max_attempts=3), *args)

    def claim(self, request_id: str, request: AdviceRequest) -> Claim | AdviceResponse:
        ref = self.coaching.document(request_id)
        token = uuid4().hex
        payload = (self.user.id, request.adviceType, request.wishItemId, request.userMessage)
        # JSON 튜플 인코딩으로 서로 다른 필드 조합이 같은 문자열이 되는 일을 피한다.
        digest = sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()

        def acquire(tx):
            now = datetime.now(UTC)
            account = self.user.get(transaction=tx, timeout=3).to_dict() or {}
            if not has_consent(account):
                raise consent_required()
            previous = ref.get(transaction=tx, timeout=3).to_dict() or {}
            if previous.get("status") == "cancelled":
                raise cancelled_error()
            if previous and previous["requestHash"] != digest:
                raise ApiError(409, "IDEMPOTENCY_CONFLICT", "같은 요청 ID의 입력이 변경되었습니다.")
            status = previous.get("status")
            if status == "completed":
                return AdviceResponse.model_validate(previous["advice"])
            if status == "processing" and previous["leaseExpiresAt"] > now:
                raise ApiError(
                    409, "REQUEST_PROCESSING", "동일한 요청이 처리 중입니다.", retryable=True
                )
            if status == "failed" and not previous["retryable"]:
                code = previous["errorCode"]
                if code == "PROCESSING_TIMEOUT":
                    return timeout_error()
                if code == "PROVIDER_TIMEOUT":
                    return ApiError(504, code, "AI 응답 시간이 초과되었습니다.")
                return ApiError(500, code, "이 요청을 다시 처리할 수 없습니다.")
            attempt_count = previous.get("attemptCount", 0)
            period_ids = previous.get("usagePeriods", [])
            if previous and attempt_count >= MAX_RETRIES:
                self._fail(tx, ref, previous, now, "PROCESSING_TIMEOUT", False)
                # 예외를 트랜잭션 바깥에서 발생시켜 failed 상태와 예약 해제를 커밋한다.
                return timeout_error()

            context = active_context(self.user, tx, request, now)
            rate = self.operations.document("advice-rate")
            rate_data = rate.get(transaction=tx, timeout=3).to_dict() or {}
            window = timedelta(minutes=10)
            requests = [t for t in rate_data.get("timestamps", []) if t > now - window]
            if len(requests) >= 10:
                error = ApiError(429, "RATE_LIMITED", "잠시 뒤 AI 코칭을 다시 요청해 주세요.")
                error.reset_at = requests[0] + window
                raise error

            # lease 재선점에서는 기존 예약을 승계한다. 정리 작업이 이미 해제한 경우만 재예약한다.
            if not period_ids:
                period_ids = usage.reserve(tx, self.user, now)
            tx.set(rate, {"timestamps": [*requests, now], "retentionExpiresAt": now + window})
            tx.set(
                ref,
                {
                    "requestId": request_id,
                    "adviceId": request_id,
                    "requestHash": digest,
                    "adviceType": request.adviceType,
                    "wishItemId": request.wishItemId,
                    "userMessage": context["userMessage"],
                    "status": "processing",
                    "createdAt": previous.get("createdAt", now),
                    "processingStartedAt": now,
                    "leaseExpiresAt": now + LEASE,
                    "leaseToken": token,
                    "attemptCount": attempt_count + int(bool(previous)),
                    "usagePeriods": period_ids,
                    "usageCharged": False,
                    "schemaVersion": SCHEMA_VERSION,
                    "routingFallbackUsed": False,
                    "modelFallbackUsed": False,
                    "retentionExpiresAt": now + RETENTION,
                },
            )
            return Claim(token, context)

        result = self.transaction(acquire)
        if isinstance(result, ApiError):
            raise result
        return result

    def _fail(self, tx, ref, record, now, code, retryable):
        entries = usage.read_usage(tx, self.user, record.get("usagePeriods", []))
        usage.settle(tx, entries, now)
        tx.update(
            ref,
            {
                "status": "failed",
                "errorCode": code,
                "retryable": retryable,
                "usagePeriods": [],
                "leaseExpiresAt": firestore.DELETE_FIELD,
            },
        )

    def fail(self, request_id: str, token: str, code: str) -> bool:
        ref = self.coaching.document(request_id)

        def fail_current(tx):
            record = ref.get(transaction=tx, timeout=3).to_dict() or {}
            if record.get("status") == "processing" and record["leaseToken"] == token:
                retryable = code == "PROVIDER_TIMEOUT" and record["attemptCount"] < MAX_RETRIES
                self._fail(tx, ref, record, datetime.now(UTC), code, retryable)
                return retryable
            return False

        return self.transaction(fail_current)

    def release_abandoned(self, request_id: str, now: datetime) -> None:
        ref = self.coaching.document(request_id)

        def release(tx):
            record = ref.get(transaction=tx, timeout=3).to_dict() or {}
            # 조회 이후 다른 실행이 선점했다면 새 lease와 예약을 그대로 유지한다.
            if record.get("status") == "processing" and record["leaseExpiresAt"] <= now:
                self._fail(
                    tx, ref, record, now, "PROCESSING_TIMEOUT", record["attemptCount"] < MAX_RETRIES
                )

        self.transaction(release)

    def finish(self, request_id: str, token: str, result) -> AdviceResponse:
        ref = self.coaching.document(request_id)

        def complete(tx):
            now = datetime.now(UTC)
            record = ref.get(transaction=tx, timeout=3).to_dict() or {}
            account = self.user.get(transaction=tx, timeout=3).to_dict() or {}
            if record.get("status") != "processing" or record["leaseToken"] != token:
                if (
                    record.get("status") == "cancelled"
                    and record.get("purgeAfterWorker")
                    and record.get("leaseToken") == token
                ):
                    tx.delete(ref)
                return cancelled_error()
            # 새 동의가 철회를 덮었더라도 철회 이전에 시작된 worker의 결과는 폐기한다.
            revoked_at = (account.get("aiConsent") or {}).get("revokedAt")
            revoked_since_claim = revoked_at and revoked_at >= record["processingStartedAt"]
            if not has_consent(account) or revoked_since_claim:
                self._cancel(tx, ref, record, now, purge=False)
                return consent_required()
            if record["leaseExpiresAt"] <= now:
                self._fail(
                    tx, ref, record, now, "PROCESSING_TIMEOUT", record["attemptCount"] < MAX_RETRIES
                )
                return timeout_error(record["attemptCount"] < MAX_RETRIES)

            entries = usage.read_usage(tx, self.user, record["usagePeriods"])
            summary = usage.settle(tx, entries, now, generated=result)
            charged = result.provider != "rule"
            response = AdviceResponse(
                **result.advice.model_dump(),
                requestId=request_id,
                adviceId=request_id,
                adviceType=record["adviceType"],
                agent=result.agent,
                provider=result.provider,
                modelFallbackUsed=result.provider != "openai",
                routingFallbackUsed="jev_routing_failed" in result.reasons,
                fallbackReasons=result.reasons,
                usage=summary,
                usageCharged=charged,
                createdAt=record["createdAt"],
            )
            # 답변과 비용 반영을 같은 커밋에 묶어 실패한 저장이 사용량만 차감하지 않게 한다.
            tx.update(
                ref,
                {
                    "status": "completed",
                    "advice": response.model_dump(),
                    "agent": result.agent,
                    "provider": result.provider,
                    "model": result.model,
                    "modelFallbackUsed": response.modelFallbackUsed,
                    "routingFallbackUsed": response.routingFallbackUsed,
                    "fallbackReasons": response.fallbackReasons,
                    "usageCharged": charged,
                    "tokenInput": result.token_input,
                    "tokenOutput": result.token_output,
                    "completedAt": now,
                    "usagePeriods": [],
                    "leaseExpiresAt": firestore.DELETE_FIELD,
                },
            )
            return response

        outcome = self.transaction(complete)
        if isinstance(outcome, ApiError):
            raise outcome
        return outcome

    def _cancel(self, tx, ref, record, now, *, purge: bool):
        entries = usage.read_usage(tx, self.user, record.get("usagePeriods", []))
        usage.settle(tx, entries, now)
        # 원문 없는 최소 tombstone만 남긴다. worker가 죽었을 때는 TTL이 제거한다.
        tx.set(
            ref,
            {
                "requestId": ref.id,
                "adviceId": ref.id,
                "status": "cancelled",
                "createdAt": record["createdAt"],
                "cancelRequestedAt": now,
                "leaseToken": record["leaseToken"],
                "purgeAfterWorker": purge,
                "retentionExpiresAt": now + (LEASE * 2 if purge else RETENTION),
            },
        )

    def set_consent(self, request_id: str, body: ConsentRequest) -> dict:
        version = get_settings().ai_policy_version
        if body.status == "granted" and body.policyVersion != version:
            raise consent_required()
        op = self.operations.document(f"consent-{request_id}")

        def save(tx):
            old_op = op.get(transaction=tx, timeout=3).to_dict()
            account = self.user.get(transaction=tx, timeout=3).to_dict() or {}
            if old_op:
                if old_op["input"] != body.model_dump():
                    raise ApiError(
                        409, "IDEMPOTENCY_CONFLICT", "같은 요청 ID의 입력이 변경되었습니다."
                    )
                return old_op["response"]
            now = datetime.now(UTC)
            previous = account.get("aiConsent") or {}
            consent = {
                "policyVersion": version,
                "status": body.status,
                "grantedAt": now if body.status == "granted" else previous.get("grantedAt"),
                "revokedAt": now if body.status == "revoked" else previous.get("revokedAt"),
            }
            result = {"requestId": request_id, **consent}
            tx.set(self.user, {"aiConsent": consent}, merge=True)
            tx.set(
                op,
                {
                    "input": body.model_dump(),
                    "response": result,
                    "retentionExpiresAt": now + RETENTION,
                },
            )
            return result

        result = self.transaction(save)
        if body.status == "revoked":
            cutoff = result["revokedAt"]
            for snapshot in self.coaching.where(
                filter=FieldFilter("status", "==", "processing")
            ).stream(timeout=5):
                self.remove(snapshot.id, cutoff=cutoff, revoke=True)
        return result

    def remove(
        self,
        target_id: str,
        *,
        cutoff: datetime | None = None,
        revoke: bool = False,
        request_id: str | None = None,
    ):
        ref = self.coaching.document(target_id)
        feedback = self.feedback.document(target_id)
        op = self.operations.document(f"delete-advice-{request_id}") if request_id else None

        def delete_or_cancel(tx):
            if op is not None:
                previous = op.get(transaction=tx, timeout=3).to_dict()
                if previous:
                    if previous["adviceId"] != target_id:
                        raise ApiError(
                            409, "IDEMPOTENCY_CONFLICT", "같은 요청 ID의 입력이 변경되었습니다."
                        )
                    return
            record = ref.get(transaction=tx, timeout=3).to_dict()
            if not record:
                if cutoff is None:
                    raise ApiError(404, "NOT_FOUND", "AI 기록을 찾을 수 없습니다.")
                return
            if revoke:
                if record.get("status") == "processing" and record["processingStartedAt"] <= cutoff:
                    self._cancel(tx, ref, record, datetime.now(UTC), purge=False)
                return
            if cutoff and record["createdAt"] > cutoff:
                return
            if record.get("status") == "processing":
                self._cancel(tx, ref, record, datetime.now(UTC), purge=True)
            elif not record.get("purgeAfterWorker"):
                tx.delete(ref)
            tx.delete(feedback)
            if op is not None:
                tx.set(
                    op,
                    {
                        "adviceId": target_id,
                        "retentionExpiresAt": datetime.now(UTC) + RETENTION,
                    },
                )

        self.transaction(delete_or_cancel)

    def clear_data(self, request_id: str) -> None:
        op = self.operations.document(f"delete-{request_id}")

        def prepare(tx):
            previous = op.get(transaction=tx, timeout=3).to_dict()
            if previous:
                return previous
            now = datetime.now(UTC)
            data = {"cutoff": now, "completed": False, "retentionExpiresAt": now + RETENTION}
            tx.set(op, data)
            return data

        operation = self.transaction(prepare)
        if operation["completed"]:
            return
        cutoff = operation["cutoff"]
        failed = 0
        # 동일 삭제 키는 같은 기준 시각을 재사용한다. 이후 만들어진 새 요청은 유지된다.
        for collection in (self.coaching, self.feedback):
            query = collection.where(filter=FieldFilter("createdAt", "<=", cutoff))
            for snapshot in query.stream(timeout=15):
                try:
                    if collection == self.coaching:
                        self.remove(snapshot.id, cutoff=cutoff)
                    else:
                        snapshot.reference.delete(
                            option=self.db.write_option(last_update_time=snapshot.update_time),
                            timeout=3,
                        )
                except (ApiError, GoogleAPIError, GoogleAuthError, ValueError):
                    failed += 1
        if failed:
            logger.warning(
                "AI deletion partially failed request_id=%s count=%d", request_id, failed
            )
            error = ApiError(
                207, "DELETE_PARTIAL_FAILURE", "일부 AI 기록을 삭제하지 못했습니다.", retryable=True
            )
            error.failed_count = failed
            raise error
        op.update({"completed": True}, timeout=3)
