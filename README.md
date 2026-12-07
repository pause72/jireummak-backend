<div align="center">

<img src="https://play-lh.googleusercontent.com/rg4cd8ImucJXNXNtKHImg0rKlXstO0NdETPEDpISHwuiRNpje9GEn7Hcl_ysg_5t_6WLmTDg02poJrLumatALQ=w120-h120" width="80" alt="지름막 앱 아이콘" />

# 지름막 AI Backend

**사기 전에, 72시간.**

한 번 더 생각하는 소비를 위한 AI 에이전트 백엔드

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-멀티%20에이전트-7C3AED?style=for-the-badge)](https://www.langchain.com/langgraph)
[![Firebase](https://img.shields.io/badge/Firebase-Authentication-DD2C00?style=for-the-badge&logo=firebase&logoColor=white)](https://firebase.google.com/)

[모바일 앱 저장소](https://github.com/pause72/jireummak) · [Google Play](https://play.google.com/store/apps/details?id=com.pause72.jireummak&hl=ko)

</div>

---

## 💡 About

사고 싶은 물건이 생겼을 때, 지름막은 바로 결제하는 대신 **72시간 동안 구매를 보류**하며 생각을 정리하도록 돕습니다.

이 저장소는 기존 Flutter 앱을 고도화하기 위한 Python 백엔드입니다. 사용자의 구매 고민을 살펴보고, 상황에 맞는 질문과 대안을 제안하는 AI 상담 경험을 만듭니다.

> 지름막은 소비를 막는 앱이 아닙니다. 한 번 더 생각하게 해주는 앱입니다.

## 🤖 AI Agent Flow

요청을 분석하는 라우터가 구매 점검, 대안 탐색, 보류 격려 중 하나를 선택합니다. 현재 구현은 **하나의 전문 역할을 선택해 응답하는 초기 흐름**이며, 여러 에이전트가 함께 결과를 만드는 협업은 아직 구현되지 않았습니다.

```mermaid
flowchart LR
    A[Flutter 앱] -->|Firebase ID 토큰 + 구매 고민| B[FastAPI]
    B --> C[요청 분류]
    C --> D[구매 점검]
    C --> E[대안 탐색]
    C --> F[보류 격려]
    D --> G[상담 응답]
    E --> G
    F --> G
```

| 역할 | 담당 내용 |
|---|---|
| 구매 점검 | 구매 필요성과 기다려 볼 이유 정리 |
| 대안 탐색 | 구매를 대신할 수 있는 선택지 제안 |
| 보류 격려 | 72시간을 기다리는 동안 공감과 격려 제공 |

## 🛠 Tech Stack

| 구분 | 기술 |
|---|---|
| API | Python 3.11–3.14 · FastAPI · Uvicorn |
| AI | LangGraph · LangChain · OpenAI API |
| 인증 | Firebase Authentication · Firebase Admin SDK |
| 개발 환경 | uv · Docker · pytest · Ruff |
| 모바일 앱 | Flutter · Riverpod · Cloud Firestore |

## 📁 Project Structure

```text
Jireummak-Backend/
├── src/app/
│   ├── main.py             # FastAPI 앱과 헬스체크
│   ├── api.py              # 상담 API와 Firebase 토큰 검증
│   ├── config.py           # 환경 변수 설정
│   └── agents/
│       └── graph.py        # LangGraph 상담 흐름
├── tests/                  # 테스트
├── .env.example            # 환경 변수 예시
├── Dockerfile              # 컨테이너 설정
├── pyproject.toml          # 의존성 및 개발 도구 설정
└── uv.lock                 # 의존성 잠금 파일
```

## 🚀 Getting Started

### 1. 준비 사항

- Python 3.11 이상 3.15 미만
- [uv](https://docs.astral.sh/uv/)
- AI 상담 호출에 사용할 OpenAI API 키
- Firebase 프로젝트와 해당 프로젝트에서 발급한 ID 토큰

### 2. 설치 및 환경 설정

```bash
uv sync --extra dev
cp .env.example .env
```

`.env`에 사용할 값을 입력합니다.

| 변수 | 설명 | 기본값 |
|---|---|---|
| `APP_ENV` | 실행 환경 이름 | `local` |
| `FIREBASE_PROJECT_ID` | ID 토큰을 발급한 Firebase 프로젝트 ID | `jireummak` |
| `OPENAI_API_KEY` | OpenAI API 키 | 빈 값 |
| `OPENAI_MODEL` | 상담에 사용할 모델 | `gpt-4.1-mini` |

Firebase Admin SDK가 인증 정보를 찾을 수 있도록 로컬에서는 [Application Default Credentials](https://cloud.google.com/docs/authentication/provide-credentials-adc)를 설정하세요. 개발용 앱과 백엔드를 연결할 때는 **같은 개발용 Firebase 프로젝트**를 사용합니다. `.env`와 인증 키는 커밋하지 않습니다.

### 3. 서버 실행

```bash
uv run uvicorn app.main:app --reload
```

| 주소 | 설명 |
|---|---|
| `http://127.0.0.1:8000/health` | 서버 상태 확인 |
| `http://127.0.0.1:8000/docs` | Swagger UI API 문서 |
| `http://127.0.0.1:8000/redoc` | ReDoc API 문서 |

## 📡 API

### `GET /health`

서버의 실행 상태와 환경 이름을 반환합니다. Firebase나 AI 모델의 연결 상태를 확인하는 엔드포인트는 아닙니다.

```json
{ "status": "ok", "environment": "local" }
```

### `POST /v1/agent/advice`

Firebase ID 토큰으로 사용자를 인증한 뒤 구매 고민에 대한 응답을 생성합니다.

```bash
curl -X POST http://127.0.0.1:8000/v1/agent/advice \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer <FIREBASE_ID_TOKEN>' \
  -d '{
    "wishItem": {
      "id": "wish-001",
      "name": "무선 헤드폰",
      "price": 199000,
      "category": "전자기기",
      "reason": "출퇴근할 때 사용하고 싶어요"
    },
    "userMessage": "정말 지금 사야 할까요?"
  }'
```

응답 형식 예시:

```json
{
  "summary": "구매 필요성을 조금 더 살펴보세요.",
  "questions": ["지금 사용 중인 제품으로 충분한가요?"],
  "buy_reasons": ["출퇴근 중 사용할 수 있어요."],
  "resist_reasons": ["기존 제품의 활용 가능성을 먼저 확인할 수 있어요."],
  "action": "72시간 뒤에도 필요한지 다시 확인해 보세요."
}
```

인증 헤더가 없거나 토큰이 유효하지 않으면 `401`, OpenAI API 키가 설정되지 않으면 `503`을 반환합니다. 실제 응답 내용은 모델과 입력에 따라 달라집니다.

## 📱 Mobile Integration

기존 앱은 Firebase Auth와 Firestore를 사용하며, 구매 보류 항목은 `users/{uid}/wishItems`에 저장합니다. 이 백엔드는 현재 요청으로 전달받은 항목을 상담에 사용하며 Firestore를 직접 읽거나 수정하지 않습니다. Flutter 앱에서의 AI API 호출과 대화 내역 저장은 아직 구현되지 않았습니다.

## 🧪 Quality Checks

```bash
uv run ruff check .
uv run pytest
```

## 🧭 Next Steps

- [ ] Firebase 인증 및 AI 응답 통합 테스트
- [ ] Flutter 상담 화면과 백엔드 API 연결
- [ ] 에이전트 역할과 평가 시나리오 구체화
- [ ] 대화 내역 저장 및 운영 배포 방안 설계

---

<div align="center">

Made with 💜 for a more thoughtful purchase.

</div>
