# 지름막 백엔드

기존 Flutter 지름막 앱을 위한 Python 기반 AI 에이전트 백엔드입니다.
지름막은 구매 전 72시간을 기다리며 소비를 돌아볼 수 있도록 돕습니다.

## 기술 구성

- Python 3.11 이상, FastAPI, LangGraph
- Firebase Auth / Firestore를 사용하는 기존 모바일 앱과 연동 예정
- uv 기반 의존성 관리, pytest, Ruff, Docker

`POST /v1/agent/advice`는 Firebase ID 토큰을 검증한 뒤 구매 판단, 대안 탐색,
보류 격려 중 한 에이전트로 요청을 전달하는 초기 구현입니다. 실제 모델 연동 및 운영 검증은 필요합니다.

## 시작하기

```bash
cp .env.example .env
uv sync --extra dev
uv run uvicorn app.main:app --reload
```

서버 실행 후 `http://127.0.0.1:8000/health`에서 상태를, `http://127.0.0.1:8000/docs`에서 API 문서를 확인할 수 있습니다.
OpenAI 연동 구현 시 `.env`의 `OPENAI_API_KEY`를 설정하세요. `.env`와 인증 키는 Git에 올리지 않습니다.
Firebase 인증에는 Application Default Credentials가 필요합니다. 요청은 `Authorization: Bearer <Firebase ID token>`과
`{"wishItem":{"name":"헤드폰","price":199000},"userMessage":"지금 사야 할까요?"}` 형식을 사용합니다.

## 구성

```text
src/app/
├── main.py       # FastAPI 앱과 헬스체크
├── config.py     # 환경 변수
└── agents/       # LangGraph 워크플로 위치
tests/            # 테스트
```

## 검증

```bash
uv run ruff check .
uv run pytest
```

## 기존 앱 연동 시 참고

모바일 앱은 Firebase Auth와 Firestore를 사용하며, 구매 보류 항목은
`users/{uid}/wishItems`에 저장됩니다. 기존 운영 데이터와 개발용 데이터를 분리하고,
모바일에서 보낸 Firebase ID 토큰을 백엔드에서 검증합니다. 현재 대화 기록이나 데이터 저장은 구현되지 않았습니다.
`.env.example`의 Firebase 프로젝트 ID는 현재 앱 설정 기준이며 개발 환경에서는 별도 프로젝트 ID를 지정하세요.
