"""Cloud Run Job에서 실행하는 만료 정리. API의 요청 처리와 독립적으로 실행된다."""

import logging
from datetime import UTC, datetime
from itertools import islice

from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from app.coaching.store import CoachingStore
from app.infrastructure.firebase import firestore_client

logger = logging.getLogger(__name__)
MAX_PER_RUN = 500


def mark_expired(tx, ref, now: datetime) -> None:
    item = ref.get(transaction=tx, timeout=3).to_dict() or {}
    # 조회 후 연장·결정된 문서가 있다면 덮어쓰지 않는다.
    if item.get("status") == "waiting" and item.get("expiresAt") and item["expiresAt"] <= now:
        tx.update(ref, {"status": "expired", "updatedAt": now})


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    now = datetime.now(UTC)
    db = firestore_client()
    # expiresAt이 없는 이전 앱 문서는 주기 작업에서 수정하지 않는다.
    # 해당 문서의 코칭 접근은 API 내부의 createdAt + 72시간 검증으로 차단한다.
    expired = (
        db.collection_group("wishItems")
        .where(filter=FieldFilter("status", "==", "waiting"))
        .where(filter=FieldFilter("expiresAt", "<=", now))
        .limit(MAX_PER_RUN)
    )
    abandoned = (
        db.collection_group("aiCoaching")
        .where(filter=FieldFilter("status", "==", "processing"))
        .where(filter=FieldFilter("leaseExpiresAt", "<=", now))
        .limit(MAX_PER_RUN)
    )
    cleaned = 0
    # 읽기 스트림을 먼저 소비해 한 건씩 정리하는 동안 조회 스트림이 만료되지 않게 한다.
    for snapshot in list(islice(expired.stream(timeout=15), MAX_PER_RUN)):
        owner = snapshot.reference.parent.parent
        if owner is not None and owner.parent == db.collection("users"):
            firestore.transactional(mark_expired)(
                db.transaction(max_attempts=3),
                snapshot.reference,
                now,
            )
            cleaned += 1
    released = 0
    for snapshot in list(islice(abandoned.stream(timeout=15), MAX_PER_RUN)):
        owner = snapshot.reference.parent.parent
        if owner is not None and owner.parent == db.collection("users"):
            CoachingStore(owner.id).release_abandoned(snapshot.id, now)
            released += 1
    logger.info("Maintenance processed wish_items=%d ai_leases=%d", cleaned, released)


if __name__ == "__main__":
    main()
