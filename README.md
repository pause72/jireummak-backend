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

이 저장소는 기존 Flutter 앱의 고도화를 위해 새롭게 시작하는 Python 백엔드 프로젝트입니다. LangGraph 기반의 AI 에이전트를 활용해 사용자의 소비 의사결정을 돕는 방향으로 기획하고 있습니다.

> 지름막은 소비를 막는 앱이 아닙니다. 한 번 더 생각하게 해주는 앱입니다.

## 📚 Project Documents

- [AI Agent 기획서](https://kyeongrak.notion.site/AI-Agent-430bf8f41a738013a34bdf0e171f74c0)
- [WBS](https://docs.google.com/spreadsheets/d/1AGBeY6UmzHrn13ysoqhULIgsagOlJ_rVsjoep-8LyuY/edit?gid=202856084#gid=202856084)

## 🌱 Project Status

프로젝트 기획과 개발 환경을 구성하는 초기 단계입니다. AI 에이전트의 역할과 구조, 앱과의 연동 방식은 기획과 개발을 진행하며 구체화할 예정입니다.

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
│   ├── api.py              # API 초기 구현
│   ├── config.py           # 환경 변수 설정
│   └── agents/
│       └── graph.py        # LangGraph 초기 구현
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
- AI 및 Firebase 기능을 사용할 경우 API 키와 Firebase 프로젝트 설정

### 2. 설치 및 환경 설정

```bash
uv sync --extra dev
cp .env.example .env
```

`.env`에 사용할 값을 입력합니다.

| 변수 | 설명 | 기본값 |
|---|---|---|
| `APP_ENV` | 실행 환경 이름 | `local` |
| `FIREBASE_PROJECT_ID` | Firebase 프로젝트 ID | `jireummak` |
| `OPENAI_API_KEY` | OpenAI API 키 | 빈 값 |
| `OPENAI_MODEL` | 사용할 모델 | `gpt-4.1-mini` |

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

## 🧪 Quality Checks

```bash
uv run ruff check .
uv run pytest
```

## 🧭 Next Steps

- [ ] 프로젝트 목표 및 핵심 기능 정의
- [ ] 사용자 시나리오 및 AI 에이전트 구조 설계
- [ ] 모바일 앱과 백엔드 연동 계획 수립

---

<div align="center">

Made with 💜 for a more thoughtful purchase.

</div>
