"""Content-Length를 신뢰하지 않는 ASGI 수신 상한과 저장 전 거절을 검증한다."""

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid1, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_firestore_emulator import headers, result
from test_firestore_emulator import local_firebase as local_firebase
from test_review_regressions import grant

from app.api import body_limit
from app.coaching.agents import graph
from app.core.config import Settings, get_settings
from app.main import app


def exchange(monkeypatch, chunks, *, length=None, key=None, disconnect=False, kind="http"):
    # 작은 한도로 raw ASGI 경계 조건을 검증한다. 배포 설정 범위는 별도 검증한다.
    monkeypatch.setattr(body_limit, "get_settings", lambda: SimpleNamespace(api_max_body_bytes=8))
    observed = {"reads": 0, "called": 0, "messages": []}
    request_headers = []
    if length is not None:
        request_headers.append((b"content-length", length))
    if key is not None:
        request_headers.append((b"x-request-id", key.encode()))
    queue = [
        {"type": "http.request", "body": part, "more_body": i < len(chunks) - 1 or disconnect}
        for i, part in enumerate(chunks)
    ]
    if disconnect:
        queue.append({"type": "http.disconnect"})

    async def receive():
        observed["reads"] += 1
        return queue.pop(0) if queue else {"type": "http.disconnect"}

    async def send(message):
        observed["messages"].append(message)

    async def downstream(scope, receive, send):
        observed["called"] += 1
        if scope["type"] != "http":
            return
        observed["body"] = (await receive())["body"]
        observed["next"] = (await receive())["type"]
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    scope = {"type": kind, "headers": request_headers, "method": "POST", "path": "/v1/agent/advice"}
    asyncio.run(body_limit.RequestBodyLimitMiddleware(downstream)(scope, receive, send))
    if observed["messages"]:
        observed["status"] = observed["messages"][0]["status"]
        if observed["status"] == 413:
            observed["error"] = json.loads(observed["messages"][1]["body"])["error"]
    return observed


@pytest.mark.parametrize("length", [b"9", b"000009", b"9" * 5000])
def test_declared_oversize_is_rejected_without_reading_body(monkeypatch, length):
    observed = exchange(monkeypatch, [b"private"], length=length)
    assert observed["status"] == 413
    assert observed["reads"] == observed["called"] == 0
    assert observed["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert observed["error"]["retryable"] is False
    assert "private" not in str(observed["messages"])


@pytest.mark.parametrize("length", [None, b"1", b"8", b"invalid", b"-1"])
def test_actual_chunks_enforce_limit_even_with_missing_or_misleading_length(monkeypatch, length):
    observed = exchange(monkeypatch, [b"1234", b"56789", b"never-consumed"], length=length)
    assert observed["status"] == 413
    assert observed["reads"] == 2
    assert observed["called"] == 0


@pytest.mark.parametrize("chunks", [[b"12345678"], [b"123", b"45678"], [b"\xea", b"\xb0\x80"]])
def test_exact_limit_and_split_utf8_are_replayed_without_changes(monkeypatch, chunks):
    observed = exchange(monkeypatch, chunks)
    assert observed["status"] == 200
    assert observed["called"] == 1
    assert observed["body"] == b"".join(chunks)
    assert observed["next"] == "http.disconnect"


def test_multibyte_limit_counts_bytes_instead_of_characters(monkeypatch):
    observed = exchange(monkeypatch, ["가나다".encode()])
    assert observed["status"] == 413  # 세 글자지만 UTF-8로 9바이트다.
    assert observed["called"] == 0


@pytest.mark.parametrize("key", [None, "invalid", str(uuid1()), str(uuid4()).upper()])
def test_size_error_uses_common_request_id_envelope(monkeypatch, key):
    observed = exchange(monkeypatch, [b"123456789"], key=key)
    expected = key.lower() if key and len(key) == 36 and key[14] == "4" else None
    assert observed["error"] == {
        "code": "PAYLOAD_TOO_LARGE",
        "message": "요청 본문이 허용된 크기를 초과했습니다.",
        "requestId": expected,
        "retryable": False,
    }


def test_disconnect_during_buffering_does_not_run_application(monkeypatch):
    observed = exchange(monkeypatch, [b"1234"], disconnect=True)
    assert observed["called"] == 0
    assert observed["messages"] == []


@pytest.mark.parametrize("kind", ["lifespan", "websocket"])
def test_non_http_scopes_pass_through_without_reading(monkeypatch, kind):
    observed = exchange(monkeypatch, [], kind=kind)
    assert observed["called"] == 1
    assert observed["reads"] == 0


@pytest.mark.parametrize("limit", [0, 32767, 1048577])
def test_body_limit_configuration_rejects_unsafe_values(limit):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, api_max_body_bytes=limit)


def test_body_limit_defaults_and_all_openapi_contracts():
    assert Settings(_env_file=None).api_max_body_bytes == 65536
    doc = TestClient(app).get("/openapi.json").json()
    for methods in doc["paths"].values():
        for operation in methods.values():
            response = operation["responses"]["413"]
            assert "PAYLOAD_TOO_LARGE" in response["description"]
            assert response["content"]["application/json"]["schema"] == {
                "$ref": "#/components/schemas/ErrorResponse"
            }


@pytest.mark.parametrize("path,method", [("/v1/agent/advice", "POST"), ("/health", "GET")])
def test_oversize_precedes_auth_schema_and_never_echoes_content(monkeypatch, path, method, caplog):
    def forbidden(*args, **kwargs):
        pytest.fail("초과 본문은 인증·저장소에 접근하지 않아야 합니다.")

    monkeypatch.setattr("app.api.dependencies.auth.verify_id_token", forbidden)
    monkeypatch.setattr("app.api.routes.CoachingStore", forbidden)
    text = "private-canary-" + "가" * 23000
    response = TestClient(app).request(
        method, path, headers={"Authorization": "Bearer invalid"}, content=text.encode()
    )
    assert response.status_code == 413
    assert response.json()["error"]["requestId"] is None
    assert "private-canary" not in response.text
    assert "private-canary" not in caplog.text


@pytest.mark.parametrize("mode", ["declared", "chunked"])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_body_boundary_with_real_auth_and_firestore(local_firebase, monkeypatch, mode, delta):
    client, ref, user, _, _ = local_firebase
    grant(client, user)
    ref.collection("wishItems").document("sample").set({"status": "decided"})
    calls = []

    async def generate(context):
        calls.append(context)
        return result("rule")

    monkeypatch.setattr(graph, "generate", generate)
    body = json.dumps(
        {"adviceType": "reflection", "wishItemId": "sample", "userMessage": "필요했을까요?"},
        ensure_ascii=False,
    ).encode()
    limit = get_settings().api_max_body_bytes
    padded = body + b" " * (limit + delta - len(body))
    auth = {**headers(user), "Content-Type": "application/json"}
    request_id = auth["X-Request-Id"]
    operations_before = {entry.id for entry in ref.collection("aiOperations").stream()}
    if mode == "declared":
        response = client.post("/v1/agent/advice", headers=auth, content=padded)
    else:

        async def run():
            async def chunks():
                for i in range(0, len(padded), 97):
                    yield padded[i : i + 97]

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://local"
            ) as session:
                return await session.post("/v1/agent/advice", headers=auth, content=chunks())

        response = asyncio.run(run())
    if delta > 0:
        assert response.status_code == 413, response.text
        assert not calls
        assert not list(ref.collection("aiCoaching").stream())
        assert not list(ref.collection("usage").stream())
        assert {entry.id for entry in ref.collection("aiOperations").stream()} == operations_before
    else:
        assert response.status_code == 200, response.text
        assert len(calls) == 1
        assert (
            ref.collection("aiCoaching").document(request_id).get().to_dict()["status"]
            == "completed"
        )


def test_maximum_unicode_question_still_fits_default_body_limit(local_firebase, monkeypatch):
    client, ref, user, _, _ = local_firebase
    grant(client, user)
    ref.collection("wishItems").document("sample").set({"status": "decided"})

    async def generate(context):
        return result("rule")

    monkeypatch.setattr(graph, "generate", generate)
    raw = json.dumps(
        {"adviceType": "reflection", "wishItemId": "sample", "userMessage": "😀" * 2000},
        ensure_ascii=True,
    ).encode()
    assert len(raw) < 32768
    response = client.post(
        "/v1/agent/advice",
        headers={**headers(user), "Content-Type": "application/json"},
        content=raw,
    )
    assert response.status_code == 200, response.text
