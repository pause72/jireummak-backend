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

이 저장소는 기존 Flutter 앱의 구매 보류 항목에 AI 코칭을 제공하는 Python 백엔드입니다. FastAPI가 인증·동의·코칭 기록을 관리하고, LangGraph가 상담 역할과 응답 제공자를 선택합니다.

> 지름막은 소비를 막는 앱이 아닙니다. 한 번 더 생각하게 해주는 앱입니다.

## 설계 문서

- [AI Agent 기획서 v2.6](https://kyeongrak.notion.site/AI-Agent-430bf8f41a738013a34bdf0e171f74c0)
- [API 설계서 v1.8](https://app.notion.com/p/432bf8f41a738157a66bdc427d974aba)
- [데이터베이스 스키마 설계서 v1.5](https://app.notion.com/p/432bf8f41a7381debbffd24bfa8a0487)
- [WBS](https://docs.google.com/spreadsheets/d/1AGBeY6UmzHrn13ysoqhULIgsagOlJ_rVsjoep-8LyuY/edit?gid=202856084#gid=202856084)

## 구현 범위

| 메서드와 경로 | 동작 |
|---|---|
| `GET /health` | 인증 및 외부 호출 없이 서비스·빌드 버전 응답 |
| `PATCH /v1/agent/consent` | 현재 정책 동의 저장 또는 철회, 처리 중 요청 취소 |
| `POST /v1/agent/advice` | 활성 보류 항목 코칭 요청, 답변 저장 및 같은 요청의 응답 재생 |
| `DELETE /v1/agent/advice/{requestId}` | 해당 답변 및 연결 피드백 삭제 |
| `DELETE /v1/agent/data` | 삭제 시작 시점까지의 AI 코칭·피드백 기록 삭제. 사용량 유지 |

이번 착수 범위는 P0입니다. 회고·인사이트·추천 질문과 피드백 등록은 P1에 해당합니다.
Flutter 연결, 기존 사용자 문서 ID 마이그레이션, 계정 탈퇴 일괄 정리, 운영 TTL·스케줄 배포는 후속 작업입니다.

## 🛠 Tech Stack

| 구분 | 기술 |
|---|---|
| API | Python 3.11–3.14 · FastAPI · Uvicorn |
| AI | LangGraph · LangChain · Jev · OpenAI · Anthropic Claude |
| 인증 | Firebase Authentication · Firebase Admin SDK |
| 개발 환경 | uv · Docker · pytest · Ruff |
| 모바일 앱 | Flutter · Riverpod · Cloud Firestore |

## 📁 Project Structure

```text
jireummak-backend/
├── src/app/
│   ├── main.py                    # FastAPI 진입점과 헬스체크
│   ├── api/
│   │   ├── routes.py              # 동의·코칭·삭제 API
│   │   ├── dependencies.py        # Firebase 인증과 X-Request-Id 검증
│   │   └── error_responses.py     # 공통 HTTP 오류 형식
│   ├── coaching/
│   │   ├── contracts.py           # 요청·응답 스키마
│   │   ├── store.py               # 코칭 선점·저장·삭제와 동의 상태
│   │   ├── usage.py               # 일·월 한도와 사용량 정산
│   │   └── agents/
│   │       ├── graph.py           # Jev 라우팅 및 OpenAI → Claude → 규칙 응답
│   │       └── guardrails.py      # 개인정보 마스킹과 입력·출력 검증
│   ├── core/                      # 환경 설정과 공통 오류
│   ├── infrastructure/            # Firebase Admin·Firestore 클라이언트 연결
│   ├── jobs/
│   │   └── maintenance.py         # 보류 항목과 AI 처리 기한 만료 정리
│   └── maintenance.py             # 기존 배치 실행 명령의 진입점
├── tests/                         # 단위·에뮬레이터 통합 테스트
├── deploy/                        # 개발용 Cloud Run 배포 스크립트
├── .env.example                   # 환경 변수 예시
├── .gcloudignore                  # Cloud Build에 업로드할 파일 범위
├── Dockerfile                     # 컨테이너 설정
├── pyproject.toml                 # 의존성 및 개발 도구 설정
└── uv.lock                        # 의존성 잠금 파일
```

API 요청은 `api/routes.py`에서 받아 `coaching/`에서 처리합니다. Firestore 연결 설정은 `infrastructure/`, 데이터 저장 규칙은 `coaching/store.py`에서 확인할 수 있습니다.

## 🚀 Getting Started

### 1. 준비 사항

- Python 3.11 이상 3.15 미만
- [uv](https://docs.astral.sh/uv/)
- AI 및 Firebase 기능을 사용할 경우 API 키와 Firebase 프로젝트 설정

### 2. 설치 및 환경 설정

```powershell
uv sync --locked --extra dev
Copy-Item .env.example .env
```

`.env`에 사용할 값을 입력합니다.

| 변수 | 설명 | 기본값 |
|---|---|---|
| `APP_ENV` | 실행 환경 이름 | `local` |
| `FIREBASE_PROJECT_ID` | Firebase 프로젝트 ID | `jireummak` |
| `OPENAI_API_KEY` | OpenAI API 키 | 빈 값 |
| `OPENAI_MODEL` | 기본 코칭 모델 | `gpt-4.1-mini` |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Claude 폴백 키와 사용할 모델 ID | 빈 값 |
| `JEV_API_KEY`, `JEV_MODEL`, `JEV_MIN_CONFIDENCE` | Jev 라우팅 키·모델·신뢰도 기준 | 빈 키, `typesafe/jev-1.14`, `0.65` |
| `AI_POLICY_VERSION` | API에서 요구하는 동의 정책 버전 | `1.0` |
| `AI_QUOTA_ENABLED` | 일·월 내부 한도 적용. 비활성화 시 남은 횟수는 null | `true` |
| `AI_DAILY_LIMIT`, `AI_MONTHLY_LIMIT` | 사용자별 일·월 안전 한도 | `30`, `500` |

로컬에서 개발용 Firebase를 연결하려면 Flutter와 백엔드에 같은 개발 프로젝트 ID를 지정하고 [Application Default Credentials](https://cloud.google.com/docs/authentication/provide-credentials-adc)를 설정하세요. Cloud Run에서는 실행 서비스 계정에 개발 또는 운영 프로젝트의 Firestore 접근 권한을 부여하고 제공자 API 키를 Secret Manager로 주입합니다. `.env`와 인증 키는 커밋하지 않습니다.

AI 제공자 키를 비워 두면 기본 규칙 응답으로 테스트할 수 있습니다. Firebase 연결과 AI 동의는 규칙 응답에도 필요합니다. 제공자가 활성화되면 동의 확인 후 상품명·가격·카테고리·구매 이유·질문만 전송하며, 텍스트의 이메일·전화번호·카드번호 패턴을 마스킹합니다.

라우팅은 [Jev Decision API](https://thejevai.com/docs), 폴백은 [Claude Messages API](https://platform.claude.com/docs/en/api/messages/create)를 사용합니다. Jev 호출은 최대 2초, OpenAI와 Claude 호출은 각각 최대 10초입니다. 코칭 API 전체 응답 예산은 25초이며, Cloud Run과 Flutter의 요청 타임아웃은 30초로 설정합니다.

### 3. 서버 실행

```bash
uv run uvicorn app.main:app --reload
```

| 주소 | 설명 |
|---|---|
| `http://127.0.0.1:8000/health` | 서버 상태 확인 |
| `http://127.0.0.1:8000/docs` | Swagger UI API 문서 |
| `http://127.0.0.1:8000/redoc` | ReDoc API 문서 |

Docker로 서버 상태를 확인하려면 백엔드 폴더에서 이미지를 빌드하고 컨테이너를 실행합니다.

```powershell
docker build -t jireummak-backend .
docker run --rm -p 127.0.0.1:8081:8080 jireummak-backend
```

`http://127.0.0.1:8081/health`는 외부 자격증명 없이 확인할 수 있습니다.
AI 기능까지 실행할 때는 필요한 환경 변수와 Firebase 인증을 컨테이너 실행 환경에 제공합니다.

### 4. Swagger로 처음 테스트하기

[로컬 Swagger](http://127.0.0.1:8000/docs)에서 API를 펼치고 **Try it out → Execute**를 누릅니다.

1. **GET /health**로 서버가 응답하는지 확인합니다.
2. **Authorize**에 Firebase ID Token을 붙여 넣습니다.
3. **PATCH /v1/agent/consent**에서 현재 정책 버전으로 동의합니다.
4. **POST /v1/agent/advice**에 보류 항목 문서 ID와 질문을 입력합니다.

새 작업의 `X-Request-Id`는 PowerShell에서 `[guid]::NewGuid().ToString()`으로 생성합니다.
같은 작업을 재시도할 때는 기존 ID와 입력을 그대로 사용합니다.

### 5. PowerShell로 코칭 요청 확인

Firestore의 `users/{Firebase UID}/wishItems/{wishItemId}`에 `status=waiting`인 개발용 항목을 준비합니다. `expiresAt`을 미래로 지정하거나 기존 데이터 형태대로 현재 `createdAt`을 저장합니다. Firebase ID Token으로 아래 요청을 전송합니다.

```powershell
$consentHeaders = @{
    Authorization = "Bearer $firebaseIdToken"
    "X-Request-Id" = [guid]::NewGuid().ToString()
}
Invoke-RestMethod http://127.0.0.1:8000/v1/agent/consent -Method Patch `
    -Headers $consentHeaders -ContentType 'application/json' `
    -Body '{"status":"granted","policyVersion":"1.0"}'

$adviceHeaders = @{
    Authorization = "Bearer $firebaseIdToken"
    "X-Request-Id" = [guid]::NewGuid().ToString()
}
Invoke-RestMethod http://127.0.0.1:8000/v1/agent/advice -Method Post `
    -Headers $adviceHeaders -ContentType 'application/json' `
    -Body '{"adviceType":"coaching","wishItemId":"wish-001","userMessage":"Do I need it now?"}'
```

동일 요청을 네트워크 오류 후 재시도할 때는 기존 `X-Request-Id`와 본문을 재사용합니다.
서버는 정규화한 요청 내용을 비교해 완료 기록을 재생하고, 처리 중이면 `409 REQUEST_PROCESSING`을 반환합니다.
새 질문에는 새 UUID v4를 사용합니다. Flutter의 답변 재조회 경로는
`users/{uid}/aiCoaching/{requestId}`입니다.

### 저장 및 운영 기준

- `aiConsent`는 매 요청과 저장 직전에 확인합니다. 처리 선점에는 60초 lease와 최대 2회 재처리를 적용합니다. 선점 토큰이 바뀌거나 기록이 삭제되면 이전 실행의 결과는 저장되지 않습니다.
- 서울 기준 일·월 사용량을 같은 Firestore 트랜잭션에서 예약하고 정산합니다. 정상 저장된 OpenAI·Claude 응답만 사용량을 차감하며, 규칙 응답·삭제·철회·방치된 lease는 예약을 해제합니다. 사용자별 10분 10회 제한은 Firestore 운영 문서로 관리합니다.
- 운영 규칙과 인덱스의 소스는 형제 저장소 `jireummak-mobile/firestore.rules`, `jireummak-mobile/firestore.indexes.json`입니다. API 연동 전 개발 Firebase에서 두 파일을 검증하고 적용합니다. 커뮤니티에서 다른 사용자의 닉네임은 기존 게시물의 저장된 표시명으로 보입니다.
- Firestore에서 `aiCoaching`, `aiFeedback`, `usage`, `aiOperations` 그룹의 `retentionExpiresAt` TTL을 설정합니다. 코칭·피드백 보관 정책은 90일이고 사용량은 기간 종료 후 13개월입니다. 코드가 타임스탬프를 기록하므로 자동 삭제는 Firestore의 TTL 설정이 필요합니다.
- Cloud Run Job 명령은 `python -m app.jobs.maintenance`입니다. 기존 `python -m app.maintenance`도 같은 작업을 실행합니다. 인덱스를 적용한 뒤 Cloud Scheduler에서 15분 간격으로 실행하도록 구성합니다. Job은 만료 보류 항목과 기한이 지난 AI lease를 각 실행 최대 500건 처리합니다. 기존 데이터의 만료는 API가 `createdAt + 72시간`으로 판단합니다.
- 답변 JSON Schema는 `Advice.model_json_schema()`와 Swagger에서 확인할 수 있습니다. 구조나 제한을 바꾸면 저장소의 `SCHEMA_VERSION`도 갱신합니다. 운영 로그에는 질문이나 답변 원문을 남기지 않습니다.

## 개발용 Cloud Run 배포

운영 앱 데이터와 분리된 **개발용 Firebase 프로젝트**에 현재 백엔드를 배포하고, 클라우드에서 인증과 코칭 저장을 확인합니다. 기존 운영 프로젝트 ID `jireummak`과 에뮬레이터 프로젝트 ID는 개발 배포 스크립트에서 거절합니다.

### 최초 준비

1. 개발 프로젝트에 Firebase Authentication과 기본 Cloud Firestore 데이터베이스를 준비합니다. 테스트 계정과 보류 항목도 이 프로젝트에 만듭니다.
2. Google Cloud CLI에서 `gcloud auth login`을 실행합니다. 개발 프로젝트에 결제 연결 및 Cloud Run·Cloud Build·Artifact Registry 설정이 필요합니다. [소스 배포 준비](https://docs.cloud.google.com/run/docs/deploying-source-code)
3. 개발 프로젝트에 실행 서비스 계정 `jireummak-ai-dev`를 만들고, Firestore 읽기·쓰기에 필요한 `roles/datastore.user`를 부여합니다. 배포자는 해당 계정을 사용할 권한이, 테스트 호출자는 Cloud Run Invoker 권한이 필요합니다. [Cloud Run 실행 계정](https://docs.cloud.google.com/run/docs/securing/service-identity) · [Firestore IAM](https://docs.cloud.google.com/firestore/native/docs/security/iam)

서울 리전의 개발용 Firestore 규칙·인덱스와 API 테스트용 이메일/비밀번호 로그인을 구성하려면 `jireummak-mobile` 폴더에서 아래 명령을 실행합니다.

```powershell
firebase deploy --only firestore,auth --config firebase.dev.json --project jireummak-ai-dev
```

### 배포와 업데이트

백엔드 폴더에서 실행합니다. `-WhatIf`로 프로젝트·리전·서비스 이름을 먼저 확인할 수 있습니다.

```powershell
$devProjectId = '실제-개발-프로젝트-ID'
.\deploy\cloud-run-dev.ps1 -ProjectId $devProjectId -WhatIf
.\deploy\cloud-run-dev.ps1 -ProjectId $devProjectId
```

기본 리전은 서울(`asia-northeast3`)이며 다른 리전을 선택할 때는 `-Region`을 전달합니다. 서비스 호출에는 IAM 인증을 사용하며 개발 인스턴스는 0~2개로 설정합니다. Cloud Build가 저장소의 Dockerfile로 이미지를 빌드하므로 로컬 Docker 엔진을 켤 필요가 없습니다. `gcloud meta list-files-for-upload`로 `.gcloudignore`가 적용된 업로드 목록을 확인할 수 있습니다. 코드가 바뀌면 같은 배포 명령을 다시 실행합니다. [Cloud Run 리전](https://docs.cloud.google.com/run/docs/locations) · [소스 업로드 제외 규칙](https://docs.cloud.google.com/sdk/gcloud/reference/topic/gcloudignore)

### 클라우드 Firestore 저장 확인

개발 계정으로 로그인해 받은 Firebase ID Token을 `$firebaseIdToken`에 준비합니다. 그 계정의 `users/{uid}/wishItems/wish-001` 문서에 상품명 `name`, `status: waiting`, 미래 시각의 `expiresAt`(Timestamp)을 넣습니다.

```powershell
$serviceUrl = gcloud run services describe jireummak-ai-dev --project=$devProjectId `
    --region=asia-northeast3 --format="value(status.url)"
$runIdToken = gcloud auth print-identity-token
$runHeaders = @{ 'X-Serverless-Authorization' = "Bearer $runIdToken" }
Invoke-RestMethod "$serviceUrl/health" -Headers $runHeaders

$headers = @{
    'X-Serverless-Authorization' = "Bearer $runIdToken"
    Authorization = "Bearer $firebaseIdToken"
    'X-Request-Id' = [guid]::NewGuid().ToString()
}
Invoke-RestMethod "$serviceUrl/v1/agent/consent" -Method Patch -Headers $headers `
    -ContentType 'application/json' -Body '{"status":"granted","policyVersion":"1.0"}'

$headers['X-Request-Id'] = [guid]::NewGuid().ToString()
$advice = Invoke-RestMethod "$serviceUrl/v1/agent/advice" -Method Post -Headers $headers `
    -ContentType 'application/json' `
    -Body '{"adviceType":"coaching","wishItemId":"wish-001","userMessage":"Do I need it now?"}'
$advice | Select-Object adviceId, status, provider, usageCharged
```

Cloud Run은 `X-Serverless-Authorization`으로 호출자를 검증하고, 백엔드는 `Authorization`의 Firebase ID Token으로 앱 사용자를 확인합니다. AI 제공자 키를 설정하지 않은 첫 배포의 정상 응답은 `status: completed`, `provider: rule`입니다. 개발용 Firebase 콘솔에서 `users/{uid}/aiCoaching/{adviceId}`를 열어 `advice` 필드가 있는지 확인합니다. [Cloud Run 개발자 인증](https://docs.cloud.google.com/run/docs/authenticating/developers) · [헤더 구성](https://docs.cloud.google.com/run/docs/authenticating/service-to-service)

## 🧪 Quality Checks

```powershell
uv run --locked --extra dev ruff check .
uv run --locked --extra dev pytest
```

Firebase CLI와 호환 JDK가 있으면 `jireummak-mobile` 폴더에서 로컬 에뮬레이터 통합 테스트를 실행합니다.

```powershell
firebase emulators:exec --only auth,firestore --project demo-jireummak "uv run --project ../jireummak-backend --locked --extra dev pytest ../jireummak-backend/tests -q"
```

통합 테스트는 가상 Firebase 프로젝트의 인증·Rules·트랜잭션을 확인하고 AI 응답에는 모의 데이터를 사용합니다.

## 개발 변경 기록

API, Firestore 필드, 환경 변수, 실행·테스트·배포 절차를 변경할 때는 관련 코드와 함께 이 README의 해당 항목을 갱신합니다.

백엔드의 `.gitignore`는 가상환경, 실제 환경 변수·인증 파일, 테스트 캐시, 빌드 결과물을 제외합니다.
`.env.example`과 `uv.lock`은 팀의 환경 설정과 의존성 재현을 위해 커밋합니다.
`.env.example`에서 변수의 역할과 기본값을, `.dockerignore`에서 이미지 빌드에 전달하지 않는
파일을 확인할 수 있습니다. `Dockerfile`에는 Python 런타임, 패키지 설치, Uvicorn 시작 단계를 정리했습니다.

---

<div align="center">

Made with 💜 for a more thoughtful purchase.

</div>
