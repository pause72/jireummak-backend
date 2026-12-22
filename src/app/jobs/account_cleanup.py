"""탈퇴 계정을 비활성화하고 데이터·Auth 계정을 재실행 가능한 순서로 정리한다."""

import argparse
from datetime import UTC, datetime, timedelta

from firebase_admin import auth, firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from app.infrastructure.firebase import firebase_app, firestore_client

PAGE_SIZE = 100


def remove_like(tx, ref, uid):
    data = ref.get(transaction=tx, timeout=3).to_dict()
    if data is None:
        return
    liked_by = data.get("likedBy", [])
    if uid in liked_by:
        remaining = [value for value in liked_by if value != uid]
        tx.update(ref, {"likedBy": remaining, "likesCount": len(remaining)})


def delete_query(db, query):
    # 삭제한 페이지는 다음 조회에서 빠진다. 실패하면 동일 UID로 남은 데이터부터 재시도한다.
    while True:
        page = list(query.limit(PAGE_SIZE).stream(timeout=15))
        if not page:
            return
        batch = db.batch()
        for snapshot in page:
            batch.delete(snapshot.reference)
        batch.commit(timeout=15)


def cleanup_account(uid: str) -> None:
    if not uid or "/" in uid or len(uid) > 128:
        raise ValueError("Invalid Firebase UID")
    db = firestore_client()
    app = firebase_app()
    # 사용자 문서 밖에 저장해 recursive delete 후에도 실패·완료 상태를 유지한다.
    job = db.collection("accountDeletionJobs").document(uid)
    now = datetime.now(UTC)
    job.set(
        {"status": "pending", "updatedAt": now, "retentionExpiresAt": now + timedelta(days=90)},
        merge=True,
    )
    try:
        user = db.collection("users").document(uid)
        user.set({"deletionPending": True}, merge=True)
        try:
            auth.update_user(uid, disabled=True, app=app)
            auth.revoke_refresh_tokens(uid, app=app)
        except auth.UserNotFoundError:
            pass
        delete_query(db, db.collection("posts").where(filter=FieldFilter("uid", "==", uid)))
        likes = db.collection("posts").where(filter=FieldFilter("likedBy", "array_contains", uid))
        while True:
            page = list(likes.limit(PAGE_SIZE).stream(timeout=15))
            if not page:
                break
            for snapshot in page:
                firestore.transactional(remove_like)(
                    db.transaction(max_attempts=3), snapshot.reference, uid
                )
        delete_query(db, db.collection("nicknames").where(filter=FieldFilter("uid", "==", uid)))
        # usage와 모든 하위 컬렉션을 포함한다. 삭제 도중 실패하면 다음 실행이 이어서 정리한다.
        db.recursive_delete(user)
        try:
            auth.delete_user(uid, app=app)
        except auth.UserNotFoundError:
            pass
        job.update({"status": "completed", "updatedAt": datetime.now(UTC)})
    except Exception as error:
        # 예외 원문·개인 데이터는 작업 기록에 남기지 않는다.
        job.set(
            {"status": "failed", "errorType": type(error).__name__, "updatedAt": datetime.now(UTC)},
            merge=True,
        )
        raise


def main():
    parser = argparse.ArgumentParser(description="탈퇴 요청이 확인된 UID의 계정과 데이터를 삭제")
    parser.add_argument("--uid", required=True)
    args = parser.parse_args()
    cleanup_account(args.uid)


if __name__ == "__main__":
    main()
