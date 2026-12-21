"""Firebase Admin 앱과 Firestore 클라이언트 초기화."""

from functools import lru_cache
from threading import Lock

import firebase_admin
from firebase_admin import firestore

from app.core.config import get_settings

_init_lock = Lock()


def firebase_app():
    # 동시 요청이 같은 이름의 SDK 앱을 중복 초기화하지 않도록 한다.
    with _init_lock:
        try:
            return firebase_admin.get_app()
        except ValueError:
            return firebase_admin.initialize_app(
                options={"projectId": get_settings().firebase_project_id}
            )


@lru_cache
def firestore_client():
    return firestore.client(app=firebase_app())
