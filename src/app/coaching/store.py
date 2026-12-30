"""사용자별 AI 기록의 선점과 정산을 관리하는 Firestore 저장소."""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

from firebase_admin import firestore
from google.api_core.exceptions import Aborted, GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.cloud.firestore_v1.base_query import FieldFilter

from app.coaching import usage
from app.coaching.context import active_context
from app.coaching.context import expiry as expiry
from app.coaching.contracts import (
    SCHEMA_VERSION,
    AdviceRequest,
    AdviceResponse,
    ConsentRequest,
    FeedbackRequest,
    FeedbackResponse,
)
from app.core.config import get_settings
from app.core.deadline import check_deadline
from app.core.errors import ApiError, consent_required
from app.core.privacy import mask_private
from app.infrastructure.firebase import firestore_client

logger = logging.getLogger(__name__)
LEASE = timedelta(seconds=60)
RETENTION = timedelta(days=90)
MAX_RETRIES = 2


@dataclass(frozen=True)
class Claim:
    token: str
    context: dict


def has_consent(data: dict) -> bool:
    consent = data.get("aiConsent") or {}
    return (
        not data.get("deletionPending", False)
        and consent.get("status") == "granted"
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
        self.deletion_fence = self.operations.document("advice-deletion")

    def transaction(self, fn, *args, allow_expired=False):
        def guarded(tx, *values):
            if not allow_expired:
                check_deadline()
            result = fn(tx, *values)
            # 스레드의 RPC가 끝난 뒤에도 확인해 만료된 작업의 새 커밋을 막는다.
            if not allow_expired:
                check_deadline()
            return result

        try:
            return firestore.transactional(guarded)(self.db.transaction(max_attempts=3), *args)
        except ValueError as error:
            # SDK는 충돌 재시도 소진을 ValueError로 감싼다. 입력·코드 오류는 그대로 전달한다.
            if not isinstance(error.__cause__, Aborted):
                raise
            raise ApiError(
                503,
                "STORAGE_UNAVAILABLE",
                "저장소가 혼잡합니다. 다시 시도해 주세요.",
                retryable=True,
            ) from error

    def claim(self, request_id: str, request: AdviceRequest) -> Claim | AdviceResponse:
        # SDK가 트랜잭션을 재시도해도 삭제 전에 시작한 요청이 새 요청으로 바뀌면 안 된다.
        started_at = datetime.now(UTC)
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

            rate = self.operations.document("advice-rate")
            rate_data = rate.get(transaction=tx, timeout=3).to_dict() or {}
            window = timedelta(minutes=10)
            requests = [t for t in rate_data.get("timestamps", []) if t > now - window]
            if len(requests) >= 10:
                error = ApiError(429, "RATE_LIMITED", "잠시 뒤 AI 코칭을 다시 요청해 주세요.")
                error.reset_at = requests[0] + window
                raise error

            context = active_context(self.user, tx, request, now)
            cutoff = self._deletion_cutoff(tx)
            if cutoff and min(started_at, previous.get("createdAt", started_at)) <= cutoff:
                # 맥락 조회 중 삭제가 끝났거나, 기존 실패 요청이 삭제 대상인 경우다.
                # 예약·선점 쓰기 전에 거절하며, 삭제가 이 읽기 뒤에 커밋되면 SDK가 재시도한다.
                raise cancelled_error()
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

    def _deletion_cutoff(self, tx) -> datetime | None:
        # 고정 문서는 TTL로 지우지 않는다. 삭제 작업 기록이 만료돼도 이전 worker를 차단한다.
        return (self.deletion_fence.get(transaction=tx, timeout=3).to_dict() or {}).get("cutoff")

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

        return self.transaction(fail_current, allow_expired=True)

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
            cutoff = self._deletion_cutoff(tx)
            if cutoff and record["createdAt"] <= cutoff:
                # 삭제 조회에서 빠진 지연 커밋도 완료 저장 직전에 회수한다.
                # 현재 worker가 취소를 확인했으므로 원문·tombstone을 남길 필요가 없다.
                entries = usage.read_usage(tx, self.user, record.get("usagePeriods", []))
                usage.settle(tx, entries, now)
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
            # 자정·월말 경계에도 현재 기간을 쓰기 전에 읽어 응답 한도를 계산한다.
            current_ids = [p[0] for p in usage.periods(now)]
            entries_by_id = {entry.id: entry for entry in entries}
            missing_ids = [period_id for period_id in current_ids if period_id not in entries_by_id]
            for entry in usage.read_usage(tx, self.user, missing_ids):
                entries_by_id[entry.id] = entry
            current_entries = [entries_by_id[period_id] for period_id in current_ids]
            usage.settle(tx, entries, now, generated=result)
            summary = usage.current_summary(current_entries, entries, now, generated=result)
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
                    "providerCalls": result.provider_calls,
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
            deletion = (
                self.db.collection("accountDeletionJobs")
                .document(self.user.id)
                .get(transaction=tx, timeout=3)
            )
            if account.get("deletionPending") or deletion.exists:
                raise ApiError(403, "FORBIDDEN", "탈퇴 처리 중인 계정입니다.")
            if old_op:
                if old_op["input"] != body.model_dump():
                    raise ApiError(
                        409, "IDEMPOTENCY_CONFLICT", "같은 요청 ID의 입력이 변경되었습니다."
                    )
                # 이전 운영 기록도 같은 동의 시각으로 재생하며 현재 동의 상태는 덮지 않는다.
                response = dict(old_op["response"])
                agreed_at = response.get("agreedAt", response.get("grantedAt"))
                return {**response, "agreedAt": agreed_at, "grantedAt": agreed_at}
            now = datetime.now(UTC)
            previous = account.get("aiConsent") or {}
            consent = {
                "policyVersion": version,
                "status": body.status,
                "agreedAt": now
                if body.status == "granted"
                else previous.get("agreedAt", previous.get("grantedAt")),
                "revokedAt": now if body.status == "revoked" else previous.get("revokedAt"),
            }
            result = {"requestId": request_id, **consent, "grantedAt": consent["agreedAt"]}
            # map 전체를 교체해 이전 grantedAt 키를 제거하고 나머지 프로필 필드는 보존한다.
            tx.set(
                self.user,
                {"documentId": self.user.id, "aiConsent": consent},
                merge=["documentId", "aiConsent"],
            )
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

    def save_feedback(self, request_id: str, body: FeedbackRequest) -> FeedbackResponse:
        advice_id = str(body.adviceId)
        advice_ref = self.coaching.document(advice_id)
        feedback_ref = self.feedback.document(advice_id)
        request_ref = self.operations.document(f"feedback-{request_id}")
        # 필드를 JSON 배열로 구분해 서로 다른 조합이 같은 입력으로 합쳐지지 않게 한다.
        payload = (self.user.id, advice_id, body.rating, body.comment)
        digest = sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()

        def save(tx):
            account = self.user.get(transaction=tx, timeout=3).to_dict() or {}
            if not has_consent(account):
                raise consent_required()
            request_snapshot = request_ref.get(transaction=tx, timeout=3)
            prior_request = request_snapshot.to_dict()
            if prior_request and prior_request["requestHash"] != digest:
                raise ApiError(409, "IDEMPOTENCY_CONFLICT", "같은 요청 ID의 입력이 변경되었습니다.")

            # 코칭 문서를 같은 트랜잭션에서 읽어 삭제와 평가 갱신이 엇갈리지 않게 한다.
            advice_snapshot = advice_ref.get(transaction=tx, timeout=3)
            advice = advice_snapshot.to_dict()
            if advice is None:
                raise ApiError(404, "ADVICE_NOT_FOUND", "AI 답변을 찾을 수 없습니다.")
            if advice.get("status") != "completed":
                raise ApiError(409, "ADVICE_NOT_COMPLETED", "완료된 답변에만 평가할 수 있습니다.")

            previous = feedback_ref.get(transaction=tx, timeout=3).to_dict()
            if prior_request:
                if (
                    previous is None
                    or request_snapshot.create_time < advice_snapshot.create_time
                    or prior_request.get("adviceCreatedAt", advice_snapshot.create_time)
                    != advice_snapshot.create_time
                ):
                    raise ApiError(
                        409,
                        "IDEMPOTENCY_CONFLICT",
                        "삭제된 평가입니다. 새 요청 ID를 사용해 주세요.",
                    )
                # 최신 평가 뒤에 이전 요청이 재전송되어도 원래 응답만 재생한다.
                return prior_request["result"]
            if previous and previous.get("lastRequestId") == request_id:
                if previous["lastRequestHash"] != digest:
                    raise ApiError(
                        409, "IDEMPOTENCY_CONFLICT", "같은 요청 ID의 입력이 변경되었습니다."
                    )
                return previous["lastResult"]

            now = datetime.now(UTC)
            result = "updated" if previous is not None else "created"
            fields = {
                "feedbackId": advice_id,
                "uid": self.user.id,
                "adviceId": advice_id,
                "rating": body.rating,
                "lastRequestId": request_id,
                "lastRequestHash": digest,
                "lastResult": result,
                "createdAt": previous["createdAt"] if previous is not None else now,
                "updatedAt": now,
                "retentionExpiresAt": now + RETENTION,
            }
            if body.comment is not None:
                fields["comment"] = mask_private(body.comment)
            tx.set(feedback_ref, fields)
            # 이전 요청 재생에 필요한 해시와 결과만 비공개 운영 문서에 남긴다.
            tx.set(
                request_ref,
                {
                    "requestHash": digest,
                    "result": result,
                    "adviceCreatedAt": advice_snapshot.create_time,
                    "retentionExpiresAt": now + RETENTION,
                },
            )
            return result

        result = self.transaction(save)
        return FeedbackResponse(
            requestId=request_id,
            feedbackId=advice_id,
            adviceId=advice_id,
            result=result,
        )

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
                self._ensure_not_deleting(tx)
                previous = op.get(transaction=tx, timeout=3).to_dict()
                if previous:
                    if previous["adviceId"] != target_id:
                        raise ApiError(
                            409, "IDEMPOTENCY_CONFLICT", "같은 요청 ID의 입력이 변경되었습니다."
                        )
                    return
            record = ref.get(transaction=tx, timeout=3).to_dict()
            if not record:
                if revoke:
                    return
                # 답변 TTL이 먼저 끝나도 사용자는 남은 피드백을 개별 삭제할 수 있다.
                record = feedback.get(transaction=tx, timeout=3).to_dict()
                if not record and cutoff is None:
                    raise ApiError(404, "NOT_FOUND", "AI 기록을 찾을 수 없습니다.")
                if not record:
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

    def _ensure_not_deleting(self, tx) -> None:
        """이미 인증된 요청도 탈퇴 후 사용자 하위 운영 문서를 다시 만들 수 없게 한다."""
        account = self.user.get(transaction=tx, timeout=3).to_dict() or {}
        deletion = (
            self.db.collection("accountDeletionJobs")
            .document(self.user.id)
            .get(transaction=tx, timeout=3)
        )
        if account.get("deletionPending") or deletion.exists:
            raise ApiError(403, "FORBIDDEN", "탈퇴 처리 중인 계정입니다.")

    def clear_data(self, request_id: str) -> None:
        op = self.operations.document(f"delete-{request_id}")

        def prepare(tx):
            # 부모와 탈퇴 작업을 같은 읽기 집합에 넣어 탈퇴 시작과 커밋 사이의 경쟁도 검증한다.
            # AI 동의는 요구하지 않는다. 철회 후에도 사용자 기록을 삭제할 수 있어야 한다.
            self._ensure_not_deleting(tx)
            previous = op.get(transaction=tx, timeout=3).to_dict()
            current_cutoff = self._deletion_cutoff(tx)
            cutoff = previous["cutoff"] if previous else datetime.now(UTC)
            if current_cutoff is None or cutoff > current_cutoff:
                # 선점·완료가 읽는 문서를 같은 트랜잭션에서 갱신해 지연 커밋과 충돌시킨다.
                # 이전 삭제 키의 재생은 최신 기준을 되돌리거나 현재 시각으로 넓히지 않는다.
                tx.set(self.deletion_fence, {"cutoff": cutoff})
            if previous:
                return previous
            now = datetime.now(UTC)
            data = {"cutoff": cutoff, "completed": False, "retentionExpiresAt": now + RETENTION}
            tx.set(op, data)
            return data

        operation = self.transaction(prepare)
        if operation["completed"]:
            return
        cutoff = operation["cutoff"]
        failed = 0
        count_exact = True
        # 동일 삭제 키는 같은 기준 시각을 재사용한다. 이후 만들어진 새 요청은 유지된다.
        for collection in (self.coaching, self.feedback):
            # 페이지를 먼저 소비해 개별 삭제 중에 조회 스트림이 만료되지 않게 한다.
            query = collection.where(filter=FieldFilter("createdAt", "<=", cutoff)).limit(100)
            cursor = None
            while True:
                try:
                    page = list((query.start_after(cursor) if cursor else query).stream(timeout=15))
                except (GoogleAPIError, GoogleAuthError):
                    remaining = collection.where(filter=FieldFilter("createdAt", "<=", cutoff))
                    if cursor:
                        remaining = remaining.start_after(cursor)
                    try:
                        failed += remaining.count().get(timeout=3)[0][0].value
                    except (GoogleAPIError, GoogleAuthError):
                        # 읽기와 집계가 모두 중단된 경우 건수는 하한이며 이를 응답에 표시한다.
                        failed += 1
                        count_exact = False
                    break
                if not page:
                    break
                for snapshot in page:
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
                cursor = page[-1]
        if failed:
            logger.warning(
                "AI deletion partially failed request_id=%s count=%d", request_id, failed
            )
            error = ApiError(
                207, "DELETE_PARTIAL_FAILURE", "일부 AI 기록을 삭제하지 못했습니다.", retryable=True
            )
            error.failed_count = failed
            error.failed_count_exact = count_exact
            raise error

        def complete_deletion(tx):
            self._ensure_not_deleting(tx)
            if not op.get(transaction=tx, timeout=3).exists:
                raise ApiError(
                    503,
                    "STORAGE_UNAVAILABLE",
                    "삭제 작업 상태를 확인할 수 없습니다.",
                    retryable=True,
                )
            tx.update(op, {"completed": True})

        self.transaction(complete_deletion)
