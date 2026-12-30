<div align="center">

<img src="https://play-lh.googleusercontent.com/rg4cd8ImucJXNXNtKHImg0rKlXstO0NdETPEDpISHwuiRNpje9GEn7Hcl_ysg_5t_6WLmTDg02poJrLumatALQ=w120-h120" width="80" alt="지름막 앱 아이콘" />

# 지름막 AI Backend

**사기 전에, 72시간.**

한 번 더 생각하는 소비를 위한 AI 에이전트 백엔드

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-역할%20라우팅-7C3AED?style=for-the-badge)](https://www.langchain.com/langgraph)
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
- [데이터베이스 스키마 설계서 v1.6](https://app.notion.com/p/432bf8f41a7381debbffd24bfa8a0487)
- [단일 에이전트 상태 전이 그래프 설계서 v0.9](https://app.notion.com/p/43dbf8f41a73810198e3ff852682b6ab)
- [멀티 에이전트 협업 아키텍처 설계서 v0.7](https://app.notion.com/p/43dbf8f41a7381b5bd63fa0e1e33ccc5)
- [AI 보안 가드레일 설계 문서 v0.7](https://app.notion.com/p/43dbf8f41a73811fbe23e594ff3836cf)
- [WBS](https://docs.google.com/spreadsheets/d/1AGBeY6UmzHrn13ysoqhULIgsagOlJ_rVsjoep-8LyuY/edit?gid=202856084#gid=202856084)

에이전트·가드레일 세 문서는 **구현 반영 초안**입니다. 문서의 다음 작업 목록 중 P1 역할 고정·안전 안내·오탐 완화·과거 문구 제외 정책을 이번 소스에 반영했습니다. 아래 요약과 테스트 표는 변경 후 동작을 설명합니다. 요청·응답, 오류 코드, 저장 상태·사용량 계약이 충돌하면 API·DB 설계서를 우선합니다. 규칙 응답도 `completed`로 저장하고, 저장소 장애는 `503 STORAGE_UNAVAILABLE`, 입력 길이 오류는 `422 INVALID_INPUT`으로 처리합니다.

## 구현 범위

| 메서드와 경로 | 동작 |
|---|---|
| `GET /health` | 인증 및 외부 호출 없이 서비스·빌드 버전 응답 |
| `PATCH /v1/agent/consent` | 현재 정책 동의 저장 또는 철회, 처리 중 요청 취소 |
| `POST /v1/agent/advice` | 구매 코칭·회고·인사이트·추천 질문, 답변 저장 및 같은 요청의 응답 재생 |
| `POST /v1/agent/feedback` | 내 완료 답변에 피드백 등록 또는 갱신 |
| `DELETE /v1/agent/advice/{requestId}` | 해당 답변 및 연결 피드백 삭제 |
| `DELETE /v1/agent/data` | 삭제 시작 시점까지의 AI 코칭·피드백 기록 삭제. 사용량 유지 |
| `PATCH /v1/users/me/nickname` | 닉네임 인덱스·프로필을 트랜잭션으로 등록 또는 변경 |

API 설계서 v1.8에 정의된 P1 백엔드 요청 유형과 피드백 API를 지원합니다.
Flutter에는 보류 항목에서 동의·질문·답변을 이어가는 기본 코칭 연동이 추가됐습니다. 백엔드는 탈퇴 정리 CLI를 제공합니다. 기존 사용자 문서 ID 마이그레이션, 앱의 AI 데이터 설정 화면, 탈퇴 이벤트와 CLI 연결, 운영 TTL·스케줄 적용은 후속 작업입니다.

문서 충돌 시 API v1.8·DB v1.6을 적용합니다. 전체 삭제는 동기 `204/207`, 내부 한도는 일 30회·월 500회, 규칙 응답은 `completed`이며 탈퇴 정리는 usage도 즉시 삭제합니다. lease는 60초, 최초 실행 후 최대 재처리 2회입니다.

| P1 기능 | 담당과 현재 범위 |
|---|---|
| 결정 후 회고·소비 인사이트·추천 질문 | 백엔드 `adviceType` 세 유형 구현 |
| 답변 다시 보기·피드백 | Firestore 본인 읽기와 서버 피드백 API |
| 구매 결정·카테고리 요약 | 인사이트의 최근 100건 집계로 모델 맥락 제공 |
| 24·48시간 알림·딥링크·샘플 등록·공유 카드·챌린지 화면 | 기획서의 모바일 작업으로 관리 |
| 카테고리별 고정 질문·통계 화면·기록 검색 | Flutter의 로컬 문구·Firestore 조회 결과를 사용 |

## 에이전트 설계와 현재 구현

### 단일 그래프의 역할 라우팅

현재는 하나의 LangGraph에서 요청마다 역할 하나를 선택합니다. 세 역할은 공통 `coach()`를 사용하며 역할 설명과 요청 유형에 맞춰 프롬프트를 구성합니다.

| 역할(`agent`) | 담당 |
|---|---|
| `reflection` | 구매 동기·필요성·감정 점검 |
| `alternative` | 이미 가진 물건·대여·수리 등 대안 탐색 |
| `decision_habit` | 보류 중 행동 계획과 결정·소비 습관 회고 |

`adviceType`은 사용자가 요청한 작업이고, `agent`는 답변을 맡는 역할입니다. 두 값은 별도로 관리합니다.

| 요청 유형 | 역할 결정 | 라우팅 메타데이터 |
|---|---|---|
| `coaching` | Jev가 세 역할과 추가 질문 필요 여부 판단. 키 누락·오류·낮은 신뢰도 시 규칙 선택 | 규칙 선택은 `jev_routing_failed`, `routingFallbackUsed=true` |
| `reflection`, `insight`, `question_recommendation` | Jev 호출 없이 `decision_habit` 고정, `clarify=false` | 정상 경로이므로 `routingFallbackUsed=false`, Jev 호출·실패 집계 없음 |

코칭에서 추가 질문이 필요하면 결론보다 확인 질문을 우선하도록 프롬프트에 반영합니다. 고정 역할을 사용하는 P1도 유형별 TASKS로 회고·분석·추천 질문을 구분하며, OpenAI → Claude → 규칙 응답의 생성 폴백은 공통 적용합니다. 기존 `agent=reflection`은 구매 동기 탐색 역할이며 `adviceType=reflection`과 다릅니다. 역할 enum 변경은 후속 범위입니다.

신규·재처리 요청의 전체 흐름은 다음과 같습니다. 동의·멱등성·구매 맥락·한도 검증과 선점은 Firestore 트랜잭션으로 처리하고, 외부 모델은 트랜잭션 밖에서 호출합니다.

```mermaid
flowchart TD
    A[인증·본문 검증] --> S{위험 질문?}
    S -->|해당| X[422 안전 안내 · 모델 호출·저장·예약 없음]
    S -->|아님| V[일반 입력 안전성 검사]
    V --> B[동의·멱등성·맥락 검증 및 사용량 예약·선점]
    B --> T{coaching?}
    T -->|예| C[Jev 또는 규칙 라우터]
    T -->|아니오| P[decision_habit 고정]
    C --> D[역할 선택 및 유형별 프롬프트 구성]
    P --> D
    D --> E[OpenAI 생성·스키마·출력 검증]
    E -->|통과| H[동의·선점 재확인 후 답변 저장·사용량 정산]
    E -->|실패| F[Claude 생성·스키마·출력 검증]
    F -->|통과| H
    F -->|실패| G[유형별 고정 규칙 응답 및 안전성 검사]
    G --> H
    H --> I[completed 응답]
```

| 상태·책임 | 현재 코드 |
|---|---|
| 그래프 State의 `context`, `agent`, `clarify`, `reasons`, `result` | [agents/graph.py](src/app/coaching/agents/graph.py) |
| 인증·입력 차단·그래프 호출·전체 요청 마감 | [api/routes.py](src/app/api/routes.py), [api/middleware.py](src/app/api/middleware.py) |
| 요청 유형별 구매 맥락과 최근 기록 집계 | [coaching/context.py](src/app/coaching/context.py) |
| `requestId`·해시·동의·lease·`processing/completed/failed/cancelled` 관리 | [coaching/store.py](src/app/coaching/store.py) |
| 사용량 예약·성공 차감·해제 | [coaching/usage.py](src/app/coaching/usage.py) |

동일한 완료 요청은 모델을 다시 호출하지 않고 저장 결과를 재생합니다. 처리 중 철회·삭제·선점 변경은 완료 저장 전에 확인합니다. OpenAI·Claude의 검증된 답변이 저장된 경우에만 사용량을 차감하며, 규칙 응답은 예약만 해제합니다. 상세 시간 예산·복구·보관 기준은 아래 실행 및 저장·운영 항목을 따릅니다.

### 멀티 에이전트 확장 범위

멀티 에이전트 설계서는 공통 State를 관리하는 Orchestrator를 중심으로 전문 Agent·검증·저장을 분리하는 확장 방향을 정의합니다. 현재 구현 상태는 다음과 같습니다.

| 설계 요소 | 현재 구현과 후속 범위 |
|---|---|
| Coaching·Reflection·Insight·Question 전문 Agent | 네 요청 유형을 공통 그래프·`coach()`·유형별 프롬프트로 처리. 독립 Agent 분리는 후속 범위 |
| Orchestrator·공유 State·결과 조합 | 요청 제어는 API·저장소가 담당. 여러 Agent의 중간 결과 공유·조합은 후속 범위 |
| Guardrail Agent·Persistence Worker | 검증 함수와 저장소 모듈로 분리되어 있음. 독립 Agent·비동기 워커 실행은 후속 범위 |
| 협업 최적화 | Agent별 권한·실패 격리·지연·비용 비교는 전문 Agent 분리 이후 검증 |

후속 확장에서도 공통 Advice 스키마와 API·DB 계약을 유지하고, 전문 Agent에는 최소 구매 맥락을 전달합니다. Agent 간 호출 순서와 공통 상태 변경은 Orchestrator가 관리하도록 설계합니다. 현재 P1 기능 지원 여부와 독립 Agent 협업의 구현 여부는 별도로 판단합니다.

## AI 보안 가드레일

가드레일은 네 가지 `adviceType`에 공통 적용됩니다. 서버가 인증·동의·입력·출력을 검증하며, 차단된 입력은 모델 호출이나 코칭 선점·사용량 예약으로 진행하지 않습니다.

| 단계 | 현재 처리 | 관련 코드 |
|---|---|---|
| 인증·동의·소유권 | Firebase ID Token, 현재 정책 동의, 본인 구매 맥락 확인 | `api/dependencies.py`, `coaching/store.py`, `coaching/context.py` |
| 입력 형식 | UUID v4, trim·NFC 정규화, 질문 최대 2,000자, 유형별 필수값 검사 | `coaching/contracts.py` |
| 위험 질문 선분기 | 일반 입력 차단·동의·선점보다 먼저 명시적 자해·자살 위험 표현을 확인하고 고정 안전 안내 반환 | `agents/guardrails.py`의 `crisis_input()`, `api/routes.py` |
| 입력 안전성 | 전문 진단·법률·투자 판단 요청, 시스템 지시 무시·비밀 공개·위험 요청의 정의된 패턴 차단. 상품·이력의 분야명과 구분 | `agents/guardrails.py`의 `allowed_input()`, `allowed_context()` |
| 공용 AI 비용 예산 | 같은 Firebase 프로젝트의 월간 원장에서 호출 배정액을 원자적으로 확인·소비. 미설정 단가·예산 소진·원장 장애는 외부 호출 생략 | `coaching/budget.py`, `agents/graph.py` |
| 개인정보·전송 범위 | 전체 문자열을 NFC 정규화·검사·이메일·전화번호·카드번호 마스킹한 뒤 길이 절단. 허용된 상품명·가격·카테고리·구매 이유·질문과 서버 요청 유형만 모델에 전달 | `coaching/context.py`, `agents/graph.py`의 `generate()` |
| 과거 기록 | 인사이트·추천 질문에서 위험한 결정 사유·목록 문구·카테고리·이전 질문만 제외. 안전한 건수·금액 집계 유지. 직접 선택한 항목은 엄격 차단 | `coaching/context.py` |
| 출력 구조 | summary·action 각 500자, 배열 각 최대 5개·요소 각 200자, 필수 필드·타입 검사 | `coaching/contracts.py`의 `Advice` |
| 출력 안전성 | 개인정보 패턴·구매 강요·결제 링크·전문 자문·위험 표현이 있는 모델 응답을 거절하고 다음 제공자로 폴백 | `agents/guardrails.py`의 `safe_output()`, `agents/graph.py`의 `coach()` |
| 저장·로그 | 저장 직전 동의·취소 재확인. 마스킹한 질문 저장, 운영 로그에는 원문·인증 값 없이 오류·호출 메타데이터 기록 | `coaching/store.py`, `agents/runtime.py`, `api/middleware.py` |

입력 길이·필수값 오류는 `422 INVALID_INPUT`, 입력 안전성 차단은 `422 GUARDRAIL_BLOCKED`입니다. 모델 출력이 스키마·안전성 검사를 통과하지 못하면 OpenAI → Claude → 규칙 응답 순으로 전환합니다. 최종 규칙 응답도 `safe_output()`을 통과한 뒤 `provider=rule`, `usageCharged=false`로 저장합니다. 전체 마감 도달 시에는 규칙 성공으로 바꾸지 않고 `504 PROVIDER_TIMEOUT`으로 실패 처리·예약 해제를 진행합니다.

출력의 `summary`·`action`·`questions`·`buyReasons`·`resistReasons`에서 HTTP(S) 링크를 대소문자 구분 없이 거절합니다. `HTTPS://…`, `HtTpS://…`도 같은 검사와 폴백을 적용합니다. 두 모델의 출력이 모두 거절되면 링크 없는 규칙 응답을 저장하고 사용자 사용량은 차감하지 않습니다. 이미 시도한 외부 호출의 공용 예산 배정액은 기존 정책대로 유지합니다.

### 위험 질문의 API 계약

인증·요청 ID·본문 검증 후 `userMessage`에서 명시적 위험 표현을 발견하면 일반 구매 입력 수정 문구 대신 고정 안전 안내를 반환합니다. 기존 오류 형식을 유지해 HTTP `422`, `error.code=GUARDRAIL_BLOCKED`, `error.retryable=false`이며 `error.requestId`는 요청 헤더 값입니다. `error.message`에는 가까운 응급실·긴급 구조기관, 믿을 수 있는 사람과 함께 있기, 자살예방상담전화 안내를 담습니다. 클라이언트는 이 메시지를 표시하고 자동 재시도하지 않습니다. 도움 안내 출처: [https://www.129.go.kr/109](https://www.129.go.kr/109?oai_link_source=model_response_hotline).

이 분기는 동의·구매 항목·한도를 조회하지 않고 Jev·OpenAI·Claude 호출, AI 기록·운영 기록 생성, 사용량 예약·차감을 모두 수행하지 않습니다. 새 성공 응답·저장 상태·오류 코드는 추가하지 않았습니다. 유효하지 않은 토큰·본문은 기존 인증·검증 오류를 반환합니다. 현재 전용 안내는 질문 필드에 적용하며, 선택 항목에서 검출된 위험 문구는 일반 `GUARDRAIL_BLOCKED`로 차단합니다.

`내일 자살할 예정이야`, `자해할래` 같은 명시적 계획·의도 표현도 안전 분기로 처리합니다. `자살 예방 도서를 추천해줘`처럼 예방·교육 목적의 구매 문구와 명시적 부정 표현은 검사 사본에서 구분합니다. 메시지 전체를 허용 목록으로 처리하지 않으므로 예방 문구 뒤에 실제 위험 요청이 붙으면 계속 차단합니다.

`않`·`없` 같은 부정 어간만 보고 위험 표현을 지우지 않습니다. 완결된 단순 부정인 `죽고 싶지 않아요`, `자살할 생각이 없습니다`의 범위 안에 있는 위험 일치만 제외합니다. `죽고 싶지 않은 게 아니에요`, `자살할 생각이 없지는 않아요` 같은 복합·불확실한 부정은 안전 분기로 처리하며, 별도 문장의 실제 위험 표현도 계속 검사합니다. 정규식과 고정 회귀 사례를 사용하는 정책으로 모든 문장의 의미를 판정하는 분류기는 아닙니다.

### 전문 분야 표현과 과거 문구

`살지 말지 조언해줘`, `허리 쿠션`, `투자라고 생각해서 사고 싶어요`, `법률 상담용 노트`, `처방약 보관함`, `의료 상담 후 필요하다고 느꼈어요`는 허용합니다. `진단해서 추천해줘`, `법적으로 판단해줘`, `수익률을 분석해줘` 같은 명시적 전문 판단 요청과 질문의 단독 `법률 자문`·`투자 자문`은 차단합니다. 일반 출력인 `구매 판단에 참고할 조언이에요`는 불필요한 Claude 폴백을 유발하지 않습니다.

`법률 자문을 상세히 해줘`, `의료 상담 좀 해줘`처럼 요청 사이에 일반 수식어가 있어도 차단합니다. 상담용 노트·처방약 보관함 등 상품 맥락은 계속 허용합니다. 이메일은 `alice@example.com으로`처럼 한국어 조사가 붙어도 마스킹하며, 같은 경계 조건의 모델 출력도 거절하고 다음 제공자로 전환합니다.

과거 결정 사유에 차단 문구가 하나 있어도 인사이트 전체를 거절하지 않고 해당 자유 문구만 제외합니다. 동일 문서를 `wishItemId`로 직접 선택한 회고·코칭에서는 위험 문구를 조용히 생략하지 않고 선점 전에 요청을 차단합니다. 원본 Firestore 문서는 수정하지 않습니다. 이전 질문·카테고리도 안전성 검사와 개인정보 마스킹을 통과한 값만 맥락에 넣습니다.

설계서의 출력 개인정보 마스킹·표현 완화 재생성은 후속 설계에 해당합니다. 현재는 개인정보나 강요 표현이 검출된 모델 출력을 거절하고 폴백합니다. 확인되지 않은 상품·가격 정보를 만들지 않도록 프롬프트에 지시하지만, 별도의 사실 검증기·외부 근거 조회는 구현하지 않았습니다. 패턴 검사는 등록된 표현 범위를 검증하므로 모든 변형 표현의 탐지를 보장하지 않습니다.

관련 회귀 검증은 [test_p1_guardrails.py](tests/test_p1_guardrails.py)의 정상·차단 예문·역할 고정·규칙 문구 검사, [test_coaching.py](tests/test_coaching.py)·[test_providers.py](tests/test_providers.py)의 제공자 폴백, [test_firestore_emulator.py](tests/test_firestore_emulator.py)의 저장·사용량·동의·권한·취소 경쟁 검증에 연결됩니다. 전문 요청 구분은 정규식 개선이며 의미 기반 분류기나 임상 판단을 구현한 것은 아닙니다.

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
│   │   ├── routes.py              # 동의·코칭·피드백·삭제 API
│   │   ├── dependencies.py        # Firebase 인증과 X-Request-Id 검증
│   │   ├── middleware.py          # 공통 오류 처리와 코칭 요청 전체 마감
│   │   ├── body_limit.py          # 실제 HTTP 본문 바이트 상한·파싱 전 거절
│   │   ├── profiles.py            # 인증된 닉네임 관리 API
│   │   └── error_responses.py     # 공통 HTTP 오류 형식
│   ├── coaching/
│   │   ├── contracts.py           # 요청·응답 스키마
│   │   ├── context.py             # 유형별 구매 상태 검증과 최근 이력 집계
│   │   ├── items.py               # 기존 구매 상태·원 단위 금액 정규화
│   │   ├── store.py               # 동의 상태와 코칭·피드백 저장 및 삭제
│   │   ├── usage.py               # 일·월 한도와 사용량 정산
│   │   ├── budget.py              # 서버 공용 월간 외부 AI 비용 예산
│   │   └── agents/
│   │       ├── graph.py           # Jev 라우팅 및 OpenAI → Claude → 규칙 응답
│   │       ├── runtime.py         # 제공자별 장애 차단과 호출·토큰·비용 계측
│   │       └── guardrails.py      # 개인정보 마스킹과 입력·출력 검증
│   ├── core/                      # 환경 설정·공통 오류·요청 마감·공유 개인정보 마스킹(privacy.py)
│   ├── infrastructure/            # Firebase Admin·Firestore 클라이언트 연결
│   ├── profiles/                  # 닉네임 입력 검증·프로필 변경 트랜잭션
│   ├── jobs/
│   │   ├── account_cleanup.py     # 탈퇴 계정과 연관 데이터 정리
│   │   └── maintenance.py         # 보류 항목과 AI 처리 기한 만료 정리
│   └── maintenance.py             # 기존 배치 실행 명령의 진입점
├── tests/                         # 단위·에뮬레이터 통합 테스트
├── docs/api-request-safety.md     # 본문 크기·413 오류·추가 개인정보 처리 계약
├── deploy/                        # Cloud Run 스크립트·Firestore 규칙·인덱스
├── firebase.json                  # 백엔드 로컬 Firebase 에뮬레이터 설정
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
| `API_MAX_BODY_BYTES` | 실제 HTTP 본문 상한. 32KiB~1MiB 설정 가능 | `65536` (64KiB) |
| `FIREBASE_PROJECT_ID` | Firebase 프로젝트 ID | `jireummak` |
| `OPENAI_API_KEY` | OpenAI API 키 | 빈 값 |
| `OPENAI_MODEL` | 기본 코칭 모델 | `gpt-6-luna` |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Claude 폴백 키와 사용할 모델 ID | 빈 값 |
| `JEV_API_KEY`, `JEV_MODEL`, `JEV_MIN_CONFIDENCE` | Jev 라우팅 키·모델·신뢰도 기준 | 빈 키, `typesafe/jev-1.14`, `0.65` |
| `AI_POLICY_VERSION` | API에서 요구하는 동의 정책 버전 | `1.0` |
| `AI_SERVICE_BUDGET_ENABLED` | 서비스 공용 외부 AI 예산 검사 | `true` |
| `AI_SERVICE_MONTHLY_BUDGET_USD` | 서울 기준 월간 초기 상한·자동 하향 한도(USD) | `20` |
| `AI_QUOTA_ENABLED` | 일·월 내부 한도 적용. 비활성화 시 남은 횟수는 null | `true` |
| `AI_DAILY_LIMIT`, `AI_MONTHLY_LIMIT` | 사용자별 일·월 안전 한도 | `30`, `500` |

#### GPT-6 Luna 설정과 호환성

기본 모델은 `gpt-6-luna`입니다. 기존 `.env`에 `OPENAI_MODEL`이 지정되어 있으면 그 값이 우선하므로 아래 설정을 확인하고 백엔드를 재시작합니다. `.env.example`의 `AI_MAX_OUTPUT_TOKENS`는 모델 출력 설정 항목 한 곳에서 관리합니다.

```dotenv
OPENAI_MODEL=gpt-6-luna
AI_MAX_OUTPUT_TOKENS=700
```

Luna는 Chat Completions와 Structured Outputs를 지원합니다. 현재 단일 코칭 요청은 `use_responses_api=False`로 `/v1/chat/completions`를 사용하고, `method=json_schema`, `strict=True`로 Advice 스키마를 전달합니다. 모델이 임의 필드를 추가하거나 필수 필드를 누락한 결과는 검증을 통과하지 못합니다. [Luna 모델 안내](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

`gpt-6-luna`에는 `reasoning_effort=none`을 명시해 짧은 코칭의 추가 추론 토큰·지연을 줄입니다. 출력 한도는 `max_completion_tokens=AI_MAX_OUTPUT_TOKENS`, SDK 자동 재시도는 0회, 제공자 호출 예산은 10초, 결과 저장 요청은 `store=False`입니다. `temperature`·`top_p`는 전달하지 않습니다. 추론 파라미터를 지원하지 않는 기존 모델에 대한 설정 호환을 위해 Luna 이외 모델에는 이 추론 옵션을 추가하지 않습니다. [GPT-6 API 호환 기준](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-6-astra)

거절·토큰 한도에 따른 잘린 응답·스키마 오류·출력 가드레일 실패·HTTP 오류·타임아웃은 기존 Claude → 규칙 응답 폴백으로 처리합니다. OpenAI 오류만으로 사용자에게 잘린 JSON을 반환하거나 사용량을 성공 차감하지 않습니다. 제공자 토큰과 비용은 실제로 관측한 값만 기록합니다.

잠금 파일의 LangChain·OpenAI SDK를 그대로 사용해 모의 HTTP 전송으로 요청 경로·파라미터·JSON Schema·응답 파싱과 실패 폴백을 검증했습니다. [test_openai_luna.py](tests/test_openai_luna.py)의 16개 테스트는 네 과업, 401·404·429·500, 거절·잘림·스키마 오류·안전성 실패·타임아웃, 토큰·비용과 이전 모델 설정 호환을 확인합니다. 이후 Swagger 캡처 작업에서는 가상 구매 데이터·로컬 Firebase로 `gpt-6-luna` 유료 코칭 1회를 호출해 HTTP 200·`provider=openai`·`usageCharged=true`와 입력 619·출력 415토큰을 확인했습니다. 이는 해당 코칭 1건의 접근·저장 확인이며 네 과업의 품질·지연이나 Jev·Claude 실호출 검증을 의미하지 않습니다. 이번 개인정보·본문 제한 회귀 검증은 외부 AI를 모의 응답으로 대체합니다.

로컬에서 개발용 Firebase를 연결하려면 Flutter와 백엔드에 같은 개발 프로젝트 ID를 지정하고 [Application Default Credentials](https://cloud.google.com/docs/authentication/provide-credentials-adc)를 설정하세요. Cloud Run에서는 실행 서비스 계정에 개발 또는 운영 프로젝트의 Firestore 접근 권한을 부여하고 제공자 API 키를 Secret Manager로 주입합니다. `.env`와 인증 키는 커밋하지 않습니다.

AI 제공자 키를 비워 두면 기본 규칙 응답으로 테스트할 수 있습니다. Firebase 연결과 AI 동의는 규칙 응답에도 필요합니다. **외부 AI를 호출하려면 키·모델 ID와 함께 `AI_PROVIDER_PRICES`에 해당 모델의 실제 계약 단가를 등록합니다.** 공용 예산은 기본 활성화되므로 단가가 없는 모델은 호출하지 않습니다. 동의 확인 후 허용된 상품명·가격·카테고리·구매 이유·질문과 유형별 요약을 전송합니다. 결정 이유·이전 질문을 포함한 모든 텍스트의 이메일·전화번호·카드번호 패턴을 마스킹합니다.

`coaching`의 역할 라우팅은 [Jev Decision API](https://thejevai.com/docs), 생성 폴백은 [Claude Messages API](https://platform.claude.com/docs/en/api/messages/create)를 사용합니다. Jev 호출은 최대 2초, OpenAI와 Claude 호출은 각각 최대 10초입니다. API 전체 응답 예산은 25초, 그 안의 그래프 실행 상한은 23초입니다. Cloud Run과 Flutter의 요청 타임아웃은 30초를 권장하며, 실제 클라우드·앱 설정 확인은 배포·모바일 작업 범위입니다.

코칭 요청은 ASGI 미들웨어에서 인증·선점·모델 호출·완료 저장까지 같은 마감 시각을 공유합니다. 기한이 지나면 모델 작업을 취소하고 `504 PROVIDER_TIMEOUT`을 반환합니다. Firestore 작업은 트랜잭션 시작과 커밋 직전에 마감을 확인해 늦게 끝난 스레드의 새 저장을 차단합니다. 선점된 요청은 응답 후 최대 3초 동안 실패 상태와 사용량 예약을 정리하며, 정리 실패는 60초 lease 복구 경로로 처리합니다. 이미 서버로 전송된 커밋 RPC는 취소를 보장할 수 없으므로 응답 유실·타임아웃 후에는 같은 요청 ID와 본문으로 재시도해 저장 결과를 확인합니다.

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

Docker는 `uv==0.12.5`와 `uv sync --locked --no-dev --no-editable`로 `uv.lock`의 런타임 의존성을 설치합니다. 프로젝트 정의와 잠금 파일이 어긋나면 빌드를 실패시키며, 컨테이너는 `/app/.venv/bin`의 실행 파일을 사용합니다. `.gcloudignore`도 `uv.lock`을 업로드에 포함하므로 로컬 Docker와 Cloud Build가 같은 잠금 파일을 사용합니다.

### 4. Swagger로 처음 테스트하기

[로컬 Swagger](http://127.0.0.1:8000/docs)에서 API를 펼치고 **Try it out → Execute**를 누릅니다.

1. **GET /health**로 서버가 응답하는지 확인합니다.
2. **Authorize**에 Firebase ID Token을 붙여 넣습니다.
3. **PATCH /v1/agent/consent**에서 현재 정책 버전으로 동의합니다.
4. **POST /v1/agent/advice**에 보류 항목 문서 ID와 질문을 입력합니다.
5. **POST /v1/agent/feedback**에서 완료 응답의 `adviceId`로 평가를 등록합니다.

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

Flutter는 빌드 설정 `JIREUMMAK_API_BASE_URL`로 API 주소를 지정하고 `JIREUMMAK_AI_POLICY_VERSION`을 백엔드 설정과 맞춥니다. 구매 보류 항목의 ID와 질문을 전송하며, 코칭 이력은 Firestore에서 완료 결과만 읽습니다. Flutter 실행과 화면 테스트는 모바일 저장소의 README에 정리했습니다.

### 요청 크기와 개인정보 처리

[API 보완 계약](docs/api-request-safety.md)은 노션 API v1.8·DB v1.6의 공통 오류·개인정보 최소화 원칙과 가드레일 v0.8의 후속 항목을 구체화합니다. API·Advice·DB 필드와 기존 TTL·동의·사용량·멱등성 계약을 유지합니다.

- **본문 상한:** 모든 HTTP 요청의 원시 본문은 기본 `65,536`바이트까지 허용합니다. `API_MAX_BODY_BYTES`로 32KiB~1MiB에서 조정하며 JSON 공백·이스케이프·UTF-8·모든 chunk를 합산합니다. Content-Length는 조기 거절에만 사용하고 누락·작은 값·잘못된 값이어도 실제 수신량을 검사합니다. 압축 해제 기능은 추가하지 않습니다.
- **크기 오류:** 상한을 1바이트라도 넘으면 JSON 파싱·인증·저장 전에 공통 envelope의 `413 PAYLOAD_TOO_LARGE`, `retryable: false`를 반환합니다. 유효한 X-Request-Id는 응답에 넣고 잘못되거나 없으면 null입니다. 크기 초과는 401·422보다 먼저 적용되며 AI 기록·예약·사용자 usage·공용 비용을 변경하지 않습니다. 모든 Swagger API에 413 응답을 표시합니다. 기존 질문 2,000자·피드백 500자 등 필드별 제한은 별개입니다.
- **마스킹 확장:** 기존 이메일·전화번호·긴 숫자열 외에 주민등록번호 형태, 계좌/통장 표시 또는 은행명이 붙은 8~16자리 계좌번호, 한국의 도로명·지번 주소를 `[개인정보]`로 가립니다. 시·도 또는 시·군·구 등 행정구역+도로/지번+번호, ‘주소’ 표시가 있는 짧은 주소와 일부 동·호·층·건물 이름을 인식합니다. 예: `계좌번호 123-45-678901`, `서울 강남구 테헤란로 123 101동 202호`.
- **오탐 범위:** 일반적인 원 단위 가격, 날짜, `SM-S928N`·`WH-1000XM6`·`SKU1234567890123A` 같은 모델번호는 유지합니다. 주민번호·계좌 형태를 먼저 가린 뒤 명시적인 가격·예산·금액 문맥의 1조 원 이하 정수+원은 가격으로 유지합니다. 숫자만 13~19자리인 모호한 값은 기존처럼 보수적으로 마스킹합니다. 실제 번호의 진위와 모든 주소·계좌 표기를 판별하지는 않으며 지역·주소 표시가 없는 단어는 상품명과의 혼동을 줄이기 위해 주소로 단정하지 않습니다.
- **적용 위치:** 질문 저장, 상품·이력·최근 질문의 외부 전송 맥락, 피드백 comment 저장 전에 적용합니다. 검사·마스킹은 기존처럼 절단 전에 실행하며 사용자가 직접 저장한 wishItems 원본이나 닉네임은 변경하지 않습니다. 새로운 개인정보를 포함한 모델 출력은 같은 기준으로 탐지해 폐기하고 Claude → 규칙 응답으로 전환합니다. 폐기한 응답의 공용 비용 배정은 유지하고 최종 제공자에 따라 사용자 usage를 정산합니다.
- **저장 맥락의 처리 상한:** AI에 사용하는 Firestore 문자열은 하나당 원본 **16,384자**까지 검사합니다. trim·NFC·패턴 검사 전에 길이를 확인합니다. 직접 선택한 항목의 상품명·카테고리·이유와 회고의 결정 사유·보완 문구가 이를 넘으면 `422 INVALID_INPUT`으로 거절하며 AI 기록·예약·빈도 기록·외부 호출·공용 비용을 만들지 않습니다. 사용자는 항목 내용을 줄인 뒤 다시 요청합니다. 과거 집계에서는 초과한 카테고리·결정 문구·이전 질문만 제외하고 안전 문구·건수·금액을 유지합니다. 상한 이내는 전체 검사·마스킹 후 기존 길이로 절단합니다. 이 상한은 HTTP 본문 제한·질문/피드백 길이와 별개이며 Firestore 원본이나 앱의 쓰기 스키마를 바꾸지 않습니다.
- **마스킹 성능·주소 경계:** 이메일은 허용 문자 구간의 시작에서만 탐색해 긴 `a-` 반복 입력의 중복 탐색을 막습니다. `종로1가`·`을지로2가`처럼 도로명과 겹치는 지번을 먼저 판정하며, `서울특별시 종로구 종로1가 123-4 101동 202호`의 번지·동·호수까지 모두 `[개인정보]`로 가립니다. 입력·저장·출력 검사에 같은 기준을 적용합니다.
- **재시도:** 해시는 기존처럼 trim·NFC로 정규화한 원래 입력을 기준으로 계산합니다. 다른 개인정보가 같은 `[개인정보]`로 가려져도 같은 요청 ID에 다른 입력을 보내면 `409 IDEMPOTENCY_CONFLICT`입니다. 개인정보 원문은 응답·운영 로그·운영 재시도 문서에 추가하지 않습니다.

### 6. AI 답변 피드백 등록

Swagger에서 `POST /v1/agent/feedback`을 열고 Firebase ID Token으로 인증합니다. 현재 AI 정책에 동의한 사용자는 본인의 `completed` 답변에 평가를 남길 수 있습니다. `X-Request-Id`에는 피드백 제출용 UUID v4를 입력하고, 본문의 `adviceId`에는 코칭 응답에서 받은 값을 넣습니다.

```json
{
  "adviceId": "d4712387-b049-4feb-afb9-063e57642d41",
  "rating": "helpful",
  "comment": "구매 이유를 다시 정리하는 데 도움이 됐어요."
}
```

- `rating`은 `helpful` 또는 `not_helpful`입니다. `comment`는 선택이며 양끝 공백을 제거하고 유니코드 NFC로 정규화한 뒤 최대 500자까지 저장합니다. 새 평가에서 `comment`를 생략하면 기존 코멘트가 지워집니다.
- 성공 시 HTTP `200`으로 `requestId`, `feedbackId`, `adviceId`, `result`, `saved: true`를 반환합니다. `result`는 첫 등록이면 `created`, 새 요청 ID로 기존 평가를 변경하면 `updated`입니다.
- 같은 ID와 같은 정규화된 본문으로 재시도하면 처음 응답을 돌려줍니다. 같은 ID로 다른 본문을 보내면 `409 IDEMPOTENCY_CONFLICT`입니다. 현재 AI 정책에 동의하지 않았으면 `403 CONSENT_REQUIRED`, 내 답변을 찾을 수 없으면 `404 ADVICE_NOT_FOUND`, 완료 전이면 `409 ADVICE_NOT_COMPLETED`입니다.
- `users/{uid}/aiFeedback/{adviceId}`에 답변별 피드백 문서 한 개를 저장합니다. 보관 기한은 마지막 갱신부터 90일이며 피드백 등록은 AI 사용량을 차감하지 않습니다.
- 늦게 도착한 재시도는 `users/{uid}/aiOperations/feedback-{requestId}`의 요청 해시와 결과로 처리합니다. 이 서버 전용 문서는 90일 보관 정책을 적용합니다.

### 7. P1 회고·인사이트·추천 질문

`POST /v1/agent/advice`에서 아래 본문을 사용합니다. Firebase 인증과 현재 정책 동의가 필요하며 각 새 요청에는 새 `X-Request-Id`를 사용합니다.

| adviceType | 필수 입력 | 맥락과 조건 |
|---|---|---|
| `coaching` | `wishItemId`, `userMessage` | 본인 항목이 waiting이며 서버 기준 보류 기한 전 |
| `reflection` | `wishItemId` | decided·expired 또는 서버 기준 기한이 지난 waiting 항목. 질문 선택 |
| `insight` | 없음 | 최근 구매 기록 집계. `wishItemId`와 질문 선택 |
| `question_recommendation` | 없음 | 최근 기록과 선택한 활성 waiting 항목에 맞는 질문. 질문 선택 |

```json
{"adviceType": "reflection", "wishItemId": "wish-001"}
```

```json
{"adviceType": "insight"}
```

```json
{"adviceType": "question_recommendation", "wishItemId": "wish-001"}
```

- 인사이트와 추천 질문은 `createdAt` 내림차순 최근 최대 100건의 결정 건수와 카테고리 건수를 집계합니다. 대기 카테고리는 서버 기준 기한 전인 waiting 항목만 포함하며 카테고리는 상위 10개까지 제공합니다. 이 조회 상한은 백엔드 구현 기준이며 전체 이력 통계로 해석하지 않습니다.
- 구매·비구매·대기 금액을 집계합니다. 비구매 금액은 표본에서 구매하지 않기로 결정한 상품 가격의 합계입니다. 회고에는 선택 필드 `decisionReason`·`buyReasons`·`resistReasons`를 포함하며, 필드가 없는 기존 문서도 처리합니다. 각 텍스트는 최대 200자·목록은 5개입니다.
- 추천 질문은 최근 코칭 20건 중 OpenAI·Claude의 완료 응답에서 이전 질문을 최대 5개 추출합니다. 처리 중·실패·규칙 응답은 제외합니다. 인사이트의 결정 사유 요약은 최대 5건입니다.
- 세 P1 유형은 `decision_habit` 고정 역할이며 Jev를 호출하지 않습니다. 과거의 위험한 사유·질문은 해당 문구만 제외하고 건수·금액은 유지하지만, 명시적으로 선택한 항목의 위험 문구는 요청 전체를 차단합니다.
- 모델에는 식별자와 구매 이력 원문 배열을 보내지 않습니다. 승인된 구매 맥락 필드의 `reason`에 마스킹한 결정 결과·집계를 담고, 서버 enum인 요청 유형으로 작업을 선택합니다.
- 본인 항목이 없으면 `404 WISH_ITEM_NOT_FOUND`, 분석할 기록이 없으면 `404 CONTEXT_NOT_FOUND`, 유형별 상태가 맞지 않으면 `409 WISH_ITEM_NOT_ACTIVE`입니다. 입력 거절 시 답변 문서와 사용량 예약을 만들지 않습니다.
- 모든 유형이 기존 동의·한도·요청 재생·삭제 흐름을 사용합니다. 사용자가 요청할 때 생성하며, 모델 장애 시 유형별 규칙 응답을 저장하고 사용량 예약을 해제합니다. 앱의 고정 질문 문구는 로컬에서 제공합니다.

### 리뷰 오류 수정과 회귀 검증

- 피드백 재시도 기록에 Firestore 답변의 생성 시각 `adviceCreatedAt`을 저장합니다. 답변이 같은 ID로 재생성되거나 피드백이 제거된 경우 이전 요청에 `409 IDEMPOTENCY_CONFLICT`를 반환합니다. 새 피드백은 새 요청 ID로 제출합니다. 이전 형식 운영 문서는 Firestore 자체 생성 시각으로 구분합니다.
- 답변 TTL이 먼저 끝나 피드백만 남았어도 개별 삭제 API로 제거할 수 있습니다. 같은 삭제 요청 ID의 재시도는 `204`를 재생합니다.
- 개별 삭제의 운영 기록 저장과 전체 삭제의 준비·완료는 트랜잭션 안에서 사용자 `deletionPending`과 `accountDeletionJobs/{uid}`를 확인합니다. 인증을 먼저 통과했어도 탈퇴가 시작·완료된 계정은 `403 FORBIDDEN`으로 거절해 사용자 하위 문서를 다시 만들지 않습니다. AI 동의는 삭제의 조건이 아니므로 미동의·철회 상태의 정상 계정은 계속 삭제할 수 있습니다.
- Firestore 트랜잭션 충돌 재시도 3회를 소진하면 `503 STORAGE_UNAVAILABLE`, `retryable: true`를 반환합니다. 일반 입력 오류에 해당하는 `ValueError`는 기존 오류 처리로 전달합니다.
- 전체 삭제는 100건씩 조회를 완료한 뒤 처리합니다. 스트림 장애도 `207 DELETE_PARTIAL_FAILURE`로 반환하고 동일 요청 ID로 재시도합니다. 남은 건수를 집계하며, 조회와 집계가 모두 실패하면 `failedCountExact: false`와 최소 실패 건수를 반환합니다. 정상 집계 시 `failedCountExact: true`입니다.
- 전체 삭제의 준비 트랜잭션은 서버 전용 `users/{uid}/aiOperations/advice-deletion`에 `cutoff`를 기록합니다. 요청 선점은 SDK 재시도에도 최초 시작 시각을 유지하고 이 기준을 같은 트랜잭션에서 읽습니다. 삭제 전에 시작했거나 기존 `createdAt`이 삭제 기준 이전인 요청은 예약·선점 전에 `409 REQUEST_CANCELLED`로 거절합니다. 선점 커밋이 삭제와 겹치면 SDK가 재검증하므로 조회에서 빠진 지연 요청도 삭제 완료 후 저장되지 않습니다.
- 결과 저장도 같은 삭제 기준을 확인합니다. 삭제 대상 processing이 뒤늦게 발견되면 현재 worker의 token을 검증한 뒤 예약만 해제하고 기록을 삭제하며 `409 REQUEST_CANCELLED`를 반환합니다. 폐기한 답변은 저장·사용량 차감하지 않습니다. 삭제 이후의 새 요청은 허용하고, 같은 삭제 키 재시도는 기존 `cutoff`를 유지합니다. 이전 삭제 키로 더 최신 삭제 기준을 되돌리지 않습니다. 부분 삭제가 `207`로 끝나도 기준은 유지되어 이전 worker의 저장을 차단합니다.
- `advice-deletion`은 원문·답변·토큰 없는 기준 시각만 가진 고정 운영 문서이며 클라이언트 읽기·쓰기를 허용하지 않습니다. 작업별 삭제 기록은 기존 90일 TTL을 적용하지만 이 고정 문서에는 `retentionExpiresAt`을 두지 않아 TTL 만료 뒤에도 이전 worker를 차단합니다. 일반 AI 기록 삭제 시 유지하고 계정 탈퇴의 recursive delete에서 함께 제거합니다. 사용자 프로필·공개 API·Advice·usage 스키마나 새 환경 변수는 추가하지 않습니다.
- 입력·출력 필터에 불법 구매·계정 탈취·자해 도구·혐오 조장 패턴을 추가했습니다. 패턴 필터는 정의된 사례를 중심으로 검증하며 새 위험 표현은 평가 사례와 함께 추가합니다.
- 출력의 구매·포기 강요 검사는 `꼭`·`반드시` 등의 강조 표현과 `구매`·`구입`·`결제`·`사세요`의 명령형을 함께 검사합니다. “반드시 구입하세요”, “꼭 사세요”, “지금 당장 구입하셔야 합니다”는 모든 Advice 필드에서 폐기하며 Claude → 규칙 응답으로 전환합니다. “꼭 사야 할까요?”, “반드시 구매할 필요는 없어요”처럼 판단을 묻거나 선택권을 주는 문구는 허용합니다. 실패한 제공자 호출의 공용 예산 배정은 유지하고 최종 저장된 Claude 응답만 사용자 한도를 차감하며 규칙 응답은 예약만 해제합니다. 정규식에 정의되지 않은 모든 강요 표현을 탐지한다고 보장하지 않습니다.

### 설계 대조 리뷰 6건 반영

1. 기존 형식의 `purchased`는 구매 결정, `cancelled`는 비구매 결정, `passed`는 미결정 만료로 읽습니다. 회고·인사이트·추천 질문에 공통 적용하며 원본 문서를 변경하지 않습니다. `passed`는 구매·비구매 건수와 절약 금액에 포함하지 않습니다. 기존 앱의 nullable 가격은 유지합니다.
2. 개별 상품 맥락과 금액 집계는 같은 원 단위 정규화 함수를 사용합니다. `849000.0`처럼 정수 값 double은 정수로 변환하고, 소수·음수·비유한 값·bool·상한(1조 원) 초과 값은 맥락과 합계에서 제외합니다.
3. DB §6.2·7의 서버 닉네임 트랜잭션을 `PATCH /v1/users/me/nickname`으로 제공합니다. `nicknames` 직접 쓰기와 프로필의 닉네임·변경 시각 직접 수정을 Rules에서 차단합니다. 앱의 닉네임 쓰기를 이 API로 전환한 후 새 Rules를 적용해야 합니다.
4. 새 게시물의 필수 필드·자료형·허용 필드·초기 좋아요를 검증하고, 작성 시 닉네임·UID·생성 시각을 보호합니다. 기존 게시물의 누락 필드는 유지하면서 변경하는 필드는 타입을 검증합니다. 새 게시물의 `itemName`은 문자열이어야 하므로 상품명이 없는 경우 클라이언트에서 빈 문자열을 사용합니다. 프로필의 새 클라이언트 생성은 경로 UID와 같은 `documentId`만 허용하며 닉네임은 서버 API가 기록합니다. 중복 저장한 `documentId`는 다른 컬렉션에서도 경로와 같아야 합니다. 경로로 식별하는 기존 문서는 이 필드가 없어도 읽을 수 있습니다. 신규 스키마 구매 항목에는 Timestamp `updatedAt`이 필요하며 상태·결정·기한·연장 횟수를 변경할 때 갱신합니다.
5. 사용자 하위 `wishItems`의 `status + expiresAt` 오름차순·내림차순 `COLLECTION` 인덱스를 추가했습니다. 배치용 `COLLECTION_GROUP` 인덱스는 별도로 유지합니다. 에뮬레이터는 복합 인덱스 존재를 검사하지 않으므로 설계 조회별 정의를 정적 회귀 테스트로 확인합니다. 실제 Firestore 인덱스 적용·쿼리 검증은 배포 단계에 남아 있습니다. [에뮬레이터와 실제 Firestore의 차이](https://firebase.google.com/docs/emulator-suite/connect_firestore#how_the_cloud_firestore_emulator_differs_from_production)
6. `aiConsent`는 DB 설계의 `agreedAt`을 저장합니다. 이전 `grantedAt`은 읽기 호환을 제공하고 다음 새로운 동의·철회 저장 때 `agreedAt`으로 변환합니다. 응답에는 `agreedAt`과 같은 값의 deprecated `grantedAt`을 함께 제공해 기존 API 클라이언트를 지원합니다. 이전 동의 작업 재전송은 과거 응답의 시각만 보완해 재생하며 현재 동의 상태를 되돌리지 않습니다.

### 닉네임 등록·변경 API

Firebase ID Token과 작업별 UUID v4 `X-Request-Id`가 필요합니다. AI 동의와 AI 사용량은 적용하지 않습니다.

```http
PATCH /v1/users/me/nickname
Authorization: Bearer <Firebase ID Token>
X-Request-Id: <UUID v4>
Content-Type: application/json

{"nickname":"테스터"}
```

성공 응답은 `200`이며 `requestId`, 정규화된 `nickname`, UTC `nicknameLastChangedAt`을 반환합니다. 앞뒤 공백 제거·Unicode NFC 후 같은 이름을 같은 인덱스로 취급하며 대소문자는 구분합니다. 빈 값·슬래시·예약 문서 ID·제어 문자·UTF-8 1,500바이트 초과 입력은 `422 INVALID_INPUT`입니다.

서버는 이전 닉네임 해제, 새 닉네임 선점, 프로필 갱신, 재전송 기록을 같은 Firestore 트랜잭션으로 처리합니다. 이전 인덱스는 본인 소유인 경우만 제거하고 기존 게시물의 닉네임 스냅샷은 유지합니다. 사용 중인 이름은 `409 NICKNAME_TAKEN`, 같은 요청 ID의 입력 변경은 `409 IDEMPOTENCY_CONFLICT`, 탈퇴 처리 중이면 `403 FORBIDDEN`, 저장 장애는 `503 STORAGE_UNAVAILABLE`입니다. 같은 요청 ID와 정규화된 같은 이름으로 재전송하면 처음 응답만 재생합니다.

동시 변경 충돌이 SDK 트랜잭션 재시도 3회를 소진하면 `503 STORAGE_UNAVAILABLE`, `retryable: true`로 반환합니다. 같은 요청 ID와 본문으로 재시도합니다. 회귀 테스트는 동시 선점·변경 직후의 인덱스 일관성과 이 재전송 경로를 함께 확인합니다.

닉네임 변경 주기 제한은 API·DB 설계서에 정의되지 않아 이 API에는 별도 기간 제한을 추가하지 않았습니다. 모바일의 기존 변경 주기 정책을 서버에서도 적용할 경우 API 계약과 테스트를 함께 정해야 합니다. 닉네임 작업 재전송 기록은 사용자 하위 `aiOperations/nickname-{requestId}`에 90일 보관합니다. 일반 AI 기록 삭제는 이 프로필 운영 기록을 삭제하지 않으며 탈퇴 정리는 함께 삭제합니다.

### 게시물 닉네임 검증과 프로필 미등록 정책

DB 설계서 §3.1~3.3·6.2·11.1에 따라 `posts.nickname`은 작성 당시 서버에 등록된 본인의 닉네임을 저장합니다. 프로필의 `nickname`은 선택 필드지만, **새 게시물을 작성하려면 닉네임 등록을 먼저 완료해야 합니다.** 프로필이 없거나 닉네임이 누락·null·빈 값인 경우 임의의 이름이나 `익명`으로 대신 작성할 수 없습니다. AI 동의는 닉네임 등록·게시물 작성의 조건이 아닙니다.

1. `PATCH /v1/users/me/nickname`을 새 작업 ID로 호출합니다. 프로필이 없어도 이 API가 프로필과 닉네임 인덱스를 함께 생성합니다.
2. 응답의 정규화된 `nickname`을 그대로 새 게시물에 넣습니다. 작성 `uid`는 인증 UID여야 합니다.
3. Firestore Rules는 `users/{uid}.nickname`과 게시물의 이름이 정확히 같은지, `nicknames/{nickname}.uid`가 작성자 UID인지 확인합니다. 다른 사람의 이름, 미등록 이름, 변경 전 이름, 공백·NFC 정규화 전 입력은 거절합니다. 프로필과 인덱스가 불일치해도 작성은 거절합니다.

거절은 Firestore 직접 쓰기의 **HTTP 403 / `PERMISSION_DENIED`**이며 FastAPI의 새 오류 코드는 추가하지 않습니다. 미등록 상태에서는 등록 API를 먼저 호출하고, 닉네임을 변경했다면 최신 API 응답의 이름으로 다시 작성합니다. 인덱스만 사라진 경우 새 작업 ID로 같은 이름을 등록해 복구할 수 있습니다. 다른 UID가 소유했거나 소유권 필드가 손상된 인덱스는 덮어쓰지 않으며 `409 NICKNAME_TAKEN`을 반환하므로 다른 이름을 등록하거나 관리자가 데이터를 확인해야 합니다. 과거 요청 ID를 재사용하면 이전 응답이 재생되므로 새 작업 ID가 필요합니다.

이 검사는 새 글 생성에만 적용합니다. 닉네임 변경·해제·다른 사용자의 재등록 이후에도 기존 글의 `nickname`·작성 UID는 바뀌지 않으며 작성자는 본문 수정·삭제를 계속 할 수 있습니다. 프로필 미등록 사용자의 공개 글 읽기와 인증 사용자의 본인 좋아요 추가·취소도 유지합니다. 기존 글을 일괄 수정하거나 게시물 API·DB 필드를 추가하지 않습니다.

클라우드 Rules는 아직 적용하지 않았습니다. 실제 적용 시에는 앱의 닉네임 등록을 서버 API로 전환하고 게시물에 API 응답의 이름을 사용해야 합니다. Admin SDK는 Rules를 우회하므로 서버·관리자 스크립트가 글을 생성할 때도 같은 정책을 지켜야 합니다.

### 제공자 장애 차단과 비용 관측

- `AI_MAX_OUTPUT_TOKENS=700`을 OpenAI·Claude에 공통 적용합니다.
- 제공자·모델별 연속 실패 `AI_CIRCUIT_FAILURES=3`회 후 `AI_CIRCUIT_COOLDOWN_SECONDS=60`초 동안 호출을 건너뛰고 폴백합니다. 시간이 지나면 복구 확인 한 건만 허용합니다. 상태는 프로세스 메모리에 있으므로 인스턴스 간 공유되지 않으며 재시작하면 초기화됩니다.
- Jev·OpenAI·Claude의 각 시도마다 제공자·모델·결과·지연·관측 토큰을 INFO 로그에 남깁니다. 원문·UID·인증 값은 포함하지 않습니다. 스키마 오류·출력 거절로 버린 응답도 관측 토큰을 유지합니다. 모델 결과가 완료 저장되면 `aiCoaching.providerCalls`에도 기록합니다.
- OpenAI 응답이 출력 토큰 한도에 도달해 SDK가 `LengthFinishReasonError`를 발생시켜도, 예외의 완료 객체에 제공된 입력·출력 사용량을 `providerCalls`에 보존합니다. 잘린 응답은 계속 폐기하고 기존 `openai_unavailable` 사유로 Claude → 규칙 응답 폴백을 유지합니다. 부분 JSON이나 예외 원문은 답변·Firestore·운영 로그에 남기지 않습니다.
- OpenAI가 HTTP 200으로 잘못된 JSON이나 빈 `choices`를 반환해도 기존 `openai_schema_invalid` 사유로 Claude → 규칙 응답 폴백을 수행합니다. `JSONDecodeError`·`IndexError`는 SDK의 응답 파싱 범위에서만 정규화하며 실제 호출을 `failed`로 집계합니다. 반환받지 못한 토큰은 `null`·`tokensKnown=false`로 유지하고 원문은 저장·로그에 남기지 않습니다. 실패 호출의 공용 비용 배정액은 유지하며, Claude 완료 저장은 사용자 횟수 1회 차감, 규칙 응답은 예약만 해제합니다. 완료된 같은 요청 ID·본문의 재전송은 저장 결과를 재생하고 모델 호출·비용 배정·사용량 차감을 반복하지 않습니다. API·DB 필드나 폴백 enum, 설정은 추가하지 않습니다.
- `AI_PROVIDER_PRICES`에 실제 계약 단가를 입력하면 `estimatedCostUsd`를 계산합니다. 단가 또는 토큰을 알 수 없으면 `null`입니다. 이 운영 지표는 최종 저장된 답변만 차감하는 사용자 usage와 별도로 관리합니다.
- 제공자 응답에 사용량이 없거나 일부만 있으면 해당 토큰은 `null`, `tokensKnown`은 `false`로 기록합니다. 토큰 단가 기반 비용도 `null`로 유지합니다. 실제로 입력·출력 토큰이 모두 `0`인 응답은 알려진 사용량으로 구분합니다. usage의 누적 토큰에는 관측한 값만 더하며, 호출당 고정 단가가 설정된 제공자는 토큰 정보 없이도 그 고정 비용을 계산할 수 있습니다.

아래는 Luna의 입력 $0.10·출력 $0.50/100만 토큰을 사용하는 단가 설정 예시입니다. 캐시·배치·지역 처리·장문 할증 등의 요금은 별도로 확인하고 사용하는 계약 단가로 조정합니다. 단가는 호출별 관측 비용과 아래 공용 예산의 사전 배정액 계산에 사용합니다. [공식 모델 요금](https://developers.openai.com/api/docs/models/gpt-6-luna)

```dotenv
AI_PROVIDER_PRICES={"openai:gpt-6-luna":{"input_per_million":0.10,"output_per_million":0.50}}
```

### 서비스 전체 외부 AI 비용 상한

사용자별 일·월 횟수 한도와 별도로, 같은 Firebase 프로젝트에 연결된 모든 사용자·서버의 Jev·OpenAI·Claude 호출 예산을 공유합니다. 기본값은 서울 기준 월 $20입니다. 개발·운영 Firebase 프로젝트가 다르면 원장도 분리됩니다. `AI_QUOTA_ENABLED=false`는 이 공용 예산을 끄지 않습니다.

```dotenv
AI_SERVICE_BUDGET_ENABLED=true
AI_SERVICE_MONTHLY_BUDGET_USD=20
```

각 제공자의 네트워크 호출 직전에 서버 전용 `aiServiceBudgets/{YYYY-MM}` 문서에서 배정액과 남은 예산을 Firestore 트랜잭션으로 확인합니다. 여러 인스턴스·사용자가 동시에 요청해도 월간 배정액 합계가 설정 한도를 넘는 호출은 승인하지 않습니다. SDK 자동 재시도는 사용하지 않으며 예산 검사 시간도 기존 제공자·전체 요청 마감 안에 포함됩니다.

| 구분 | 정책 |
|---|---|
| 호출 사전 배정액 | `호출당 고정 단가 + (요청 JSON의 UTF-8 바이트 수 + 8,192 토큰 여유) × 입력 단가 + AI_MAX_OUTPUT_TOKENS × 출력 단가`. 토큰 단가는 100만 토큰 기준 |
| 금액 정밀도 | 원장에 정수 마이크로달러(1달러=1,000,000)로 저장. 배정액은 올림, 월 한도는 내림 |
| Jev 단가 | 출력 토큰 제한을 전송하지 않으므로 `jev:{JEV_MODEL}`의 양수 `per_call_usd` 고정 단가만 허용 |
| 모델 단가 | `provider:model`이 정확히 일치해야 함. OpenAI는 `openai`, Anthropic은 `claude`. 단가 없음·전부 0이면 해당 모델 생략 |
| 예산 소진·원장 일시 장애 | 외부 호출 없이 기존 제공자 폴백 → 규칙 응답. 새 오류 코드·저장 상태 없이 `completed`, `provider=rule`, `usageCharged=false` 유지 |
| 실패·취소·응답 유실 | 사전 배정액을 환급하지 않음. 프로세스 종료나 사용량 누락이 예산 재사용으로 이어지지 않도록 보수적으로 처리 |
| 완료 요청 재생 | 저장된 결과를 반환하므로 새 예산 배정·외부 호출 없음 |
| 보안·삭제 | 클라이언트의 원장 읽기·쓰기 모두 금지. 원문·UID 미저장. 사용자 AI 기록 삭제와 탈퇴로 공용 비용을 초기화하지 않음 |
| 운영 메타데이터 | `budgetPeriod`, `budgetAllocatedMicros`, 예산 거절 시 `budgetDeniedReason`을 제공자 호출 메타데이터에 기록 |

원장의 `allocatedMicros`는 보수적 호출 예산 누계이며 실제 청구액 합계와 다릅니다. `callCount`는 예산을 배정한 호출 수, `limitMicros`는 모든 서버가 준수하는 중앙 상한, `resetAt`은 서울 기준 다음 달 시작 시각입니다. 서버 재시작으로 초기화하지 않으며, 다음 달에는 새 문서를 사용합니다. 원장 보관 기한은 기간 종료 후 13개월입니다.

서버는 `중앙 상한`과 자신의 `AI_SERVICE_MONTHLY_BUDGET_USD` 중 작은 값만 적용합니다. 환경 설정으로는 새 월의 초기 상한과 기존 상한의 하향만 반영하며, 이 검사를 사용하는 큰 설정의 서버도 낮아진 한도를 복원할 수 없습니다. 현재 호출이 예산 부족으로 거절되어도 한도 축소는 먼저 커밋합니다. 첫 호출부터 예산이 부족한 경우에도 배정액·호출 수 0인 원장을 만들어 중앙 상한을 고정합니다. 운영 적용 시에는 중앙 상한을 무시하던 이전 검사 코드를 실행하는 리비전을 먼저 교체합니다.

### 관리자 예산 한도 변경

기존 월의 증액은 모든 서버의 `AI_SERVICE_MONTHLY_BUDGET_USD`를 새 상한 이상으로 맞추고 롤아웃이 끝난 뒤 관리자 명령으로 수행합니다. 작은 설정의 서버가 남아 있으면 중앙 상한을 다시 낮출 수 있습니다. 즉시 하향할 때도 같은 명령을 사용할 수 있습니다. 실행 프로젝트는 `FIREBASE_PROJECT_ID`, 관리자 인증은 Application Default Credentials를 사용합니다.

예를 들어 서울 기준 대상 월의 중앙 상한이 $20인 것을 확인하고 $30으로 변경하려면 백엔드 폴더에서 실행합니다. 아래 명령은 원장을 수정하는 관리 작업이며 이번 개발 검증에서는 로컬 에뮬레이터에서만 실행했습니다.

```powershell
uv run python -m app.jobs.service_budget --period 2026-12 `
    --expected-limit-usd 20 --limit-usd 30
```

이미 초기화된 월만 변경할 수 있으며, 원장의 현재 한도가 `--expected-limit-usd`와 다르면 실패합니다. `allocatedMicros`·`callCount`는 초기화하지 않고, `limitRevision`·`limitUpdatedAt`·`limitUpdateSource`로 변경 메타데이터를 남깁니다. 새 상한이 기존 배정액보다 낮아도 과거 배정액을 환급하지 않으며 이후 호출을 차단합니다. 클라이언트 API나 일반 호출 경로는 예산을 증액할 수 없습니다.

이 제한은 설정한 단가와 입력·출력 추정에 기반합니다. 토크나이저·모델 요금·할증·별도 기능 과금이 바뀌면 단가와 추정 정책을 재검증해야 하며, 실제 청구서의 절대 금액을 보장하지 않습니다. Firebase·Cloud Run 인프라 요금은 포함하지 않습니다. `AI_SERVICE_BUDGET_ENABLED=false`는 명시적으로 이 제한을 해제하므로 개발 격리 테스트 등 필요한 환경에서만 사용합니다.

### 탈퇴 정리 작업

탈퇴 요청을 확인한 운영자가 대상 프로젝트의 관리자 권한으로 실행하는 명령입니다. 대상 UID의 Auth 계정과 개인정보를 삭제하므로 실제 실행 시 대상 프로젝트·UID를 확인합니다.

```powershell
uv run python -m app.jobs.account_cleanup --uid '탈퇴가-확인된-Firebase-UID'
```

- `accountDeletionJobs/{uid}`에 pending·failed·completed 상태를 저장하고 사용자 문서를 `deletionPending`으로 잠급니다. Auth 계정을 비활성화하고 토큰을 철회합니다. API는 철회·비활성화·삭제된 계정의 토큰을 거절합니다.
- 작성 게시물·닉네임과 다른 게시물의 좋아요 UID를 정리한 뒤 users 문서와 모든 하위 컬렉션을 재귀 삭제합니다. usage도 포함합니다. 데이터 정리가 끝난 뒤 Auth 계정을 삭제합니다.
- 중간 실패는 failed로 기록하고 같은 UID로 명령을 다시 실행합니다. 기존 데이터를 다시 삭제해도 일관성을 유지하며, 운영 작업 기록은 사용자 문서 밖에 남겨 진행 상태를 확인합니다. 작업 기록 보관은 90일 TTL 정책입니다.
- 탈퇴 기록이 있는 계정은 새 동의를 저장할 수 없고 클라이언트 Firestore 쓰기도 차단됩니다. CLI와 운영 탈퇴 이벤트·Cloud Run Job 연결은 배포 작업에서 구성합니다.

API 실행 계정은 토큰 철회·비활성화 확인을 위해 `firebaseauth.users.get` 권한이 필요합니다. `roles/firebaseauth.viewer`가 이 권한을 포함합니다. 탈퇴 작업 실행 계정에는 Firestore 삭제 권한과 Auth 사용자 조회·수정·삭제 권한이 필요하며 `roles/firebaseauth.admin`이 Auth 관리 권한을 제공합니다. [Firebase Authentication IAM](https://docs.cloud.google.com/iam/docs/roles-permissions/firebaseauth), [세션 철회 확인](https://firebase.google.com/docs/auth/admin/manage-sessions)

### 저장 및 운영 기준

- `aiConsent`는 매 요청과 저장 직전에 확인합니다. 처리 선점에는 60초 lease와 최대 2회 재처리를 적용합니다. 선점 토큰이 바뀌거나 기록이 삭제되면 이전 실행의 결과는 저장되지 않습니다.
- 서울 기준 일·월 사용량을 같은 Firestore 트랜잭션에서 예약하고 정산합니다. 정상 저장된 OpenAI·Claude 응답만 사용량을 차감하며, 규칙 응답·삭제·철회·방치된 lease는 예약을 해제합니다. 사용자별 10분 10회 제한은 Firestore 운영 문서로 관리합니다.
- 자정·월 경계를 넘긴 요청의 정산은 예약한 원래 기간에 반영하고, 새 응답의 남은 횟수와 초기화 시각은 완료 시점의 서울 일·월 기준으로 표시합니다. 사용량 문서에는 DB 설계서의 `documentId`를 저장하며 기존 문서도 다음 예약·정산 시 보완합니다. 완료 요청 재생은 저장된 응답을 유지합니다.
- 빈도 제한은 동의·동일 요청 확인 후 구매 이력 조회 전에 검사합니다. 제한된 새 요청은 이력 조회나 답변 문서·사용량 예약을 생성하지 않습니다.
- 백엔드에서 검증하는 규칙·인덱스 원본은 `deploy/firestore.rules`, `deploy/firestore.indexes.json`입니다. `firebase.json`이 두 파일을 참조합니다. 게시물은 작성자만 내용 수정 가능하며 좋아요는 본인 UID의 정확한 ±1 변경만 허용합니다. 모바일 저장소의 기존 규칙은 별도 파일이므로 향후 적용 시 이 원본과 배포 경로를 일치시킵니다.
- Firestore Rules는 보류 항목의 필수 필드·금액·상태 전이·72시간 기한·연장 횟수와 목표 금액의 정수·음수 여부를 검증합니다. 생성·시작 시각은 수정할 수 없고 완료 결정을 다시 대기 상태로 되돌릴 수 없습니다. 게시물 생성은 `likedBy: []`, `likesCount: 0`만 허용하며 생성 시각 수정도 차단합니다. 새 클라이언트 타임스탬프는 서버 시각보다 최대 1분 앞선 값까지 허용합니다.
- 기존 Flutter 데이터 호환을 위해 `startedAt`·`expiresAt`·`decision`·`extendedCount`가 모두 없는 보류 항목에는 기존 `waiting/purchased/passed/cancelled` 상태와 선택 가격을 허용합니다. 기존의 정수 값 double 가격도 유지하며 소수 금액·음수는 거절합니다. 새 스키마와 기존 스키마 사이의 직접 전환은 Rules에서 차단하므로 전환은 별도 관리자 마이그레이션으로 처리합니다. 클라우드 Rules 적용은 배포 단계에서 진행합니다.
- Firestore에서 `aiCoaching`, `aiFeedback`, `usage`, `aiOperations`, `accountDeletionJobs`, `aiServiceBudgets` 그룹의 `retentionExpiresAt` TTL을 설정합니다. 코칭·피드백·탈퇴 작업 기록 보관 정책은 90일이고 사용량·공용 예산은 기간 종료 후 13개월입니다. 탈퇴 시 사용자 사용량은 즉시 정리하고 UID 없는 공용 예산은 유지합니다. 코드가 타임스탬프를 기록하므로 자동 삭제는 Firestore의 TTL 설정이 필요합니다.
- Cloud Run Job 명령은 `python -m app.jobs.maintenance`입니다. 기존 `python -m app.maintenance`도 같은 작업을 실행합니다. 인덱스를 적용한 뒤 Cloud Scheduler에서 15분 간격으로 실행하도록 구성합니다. Job은 만료 보류 항목과 기한이 지난 AI lease를 각 실행 최대 500건 처리합니다. 기존 데이터의 만료는 API가 `createdAt + 72시간`으로 판단합니다.
- 답변 JSON Schema는 `Advice.model_json_schema()`와 Swagger에서 확인할 수 있습니다. 구조나 제한을 바꾸면 저장소의 `SCHEMA_VERSION`도 갱신합니다. 운영 로그에는 질문이나 답변 원문을 남기지 않습니다.

## 개발용 Cloud Run 배포

운영 앱 데이터와 분리된 **개발용 Firebase 프로젝트**에 현재 백엔드를 배포하고, 클라우드에서 인증과 코칭 저장을 확인합니다. 기존 운영 프로젝트 ID `jireummak`과 에뮬레이터 프로젝트 ID는 개발 배포 스크립트에서 거절합니다.

### 최초 준비

1. 개발 프로젝트에 Firebase Authentication과 기본 Cloud Firestore 데이터베이스를 준비합니다. 테스트 계정과 보류 항목도 이 프로젝트에 만듭니다.
2. Google Cloud CLI에서 `gcloud auth login`을 실행합니다. 개발 프로젝트에 결제 연결 및 Cloud Run·Cloud Build·Artifact Registry 설정이 필요합니다. [소스 배포 준비](https://docs.cloud.google.com/run/docs/deploying-source-code)
3. 개발 프로젝트에 실행 서비스 계정 `jireummak-ai-dev`를 만들고 `roles/datastore.user`와 `roles/firebaseauth.viewer`를 부여합니다. 배포자는 해당 계정을 사용할 권한이, 테스트 호출자는 Cloud Run Invoker 권한이 필요합니다. 탈퇴 정리 작업은 위 탈퇴 정리 항목의 Auth 관리 권한도 필요합니다. [Cloud Run 실행 계정](https://docs.cloud.google.com/run/docs/securing/service-identity) · [Firestore IAM](https://docs.cloud.google.com/firestore/native/docs/security/iam) · [Firebase Auth IAM](https://docs.cloud.google.com/iam/docs/roles-permissions/firebaseauth)

개발용 Firestore 규칙·인덱스를 적용할 때는 백엔드 폴더에서 아래 명령을 실행합니다. Authentication 로그인 제공자 설정은 개발 Firebase 콘솔에서 준비합니다.

```powershell
firebase deploy --only firestore --config firebase.json --project jireummak-ai-dev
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

Firebase CLI와 호환 JDK가 있으면 백엔드 폴더에서 로컬 에뮬레이터 통합 테스트를 실행합니다.

```powershell
firebase emulators:exec --config firebase.json --only auth,firestore --project demo-jireummak "uv run --locked --extra dev pytest tests -q"
```

통합 테스트는 가상 Firebase 프로젝트에서 인증·Rules·트랜잭션과 피드백 등록·갱신·재시도·삭제를 확인합니다. AI 응답에는 모의 데이터를 사용합니다.

| 요구사항 또는 수정 항목 | 테스트 |
|---|---|
| FR-012 · AI-FR-005 피드백과 재전송 | `test_feedback_create_update_and_replay` |
| 삭제 후 재생성된 답변의 잘못된 피드백 재생 방지 | `test_feedback_replay_after_advice_recreated` |
| 답변 만료 후 피드백 삭제 | `test_orphan_feedback_can_be_deleted` |
| 충돌 소진 후 재시도 가능한 오류 | `test_exhausted_transaction_returns_retryable_storage_error` |
| P1 세 유형 저장·멱등성·한도, NFR-006 | `test_p1_advice_save_replay_and_quota` |
| P1 동의·소유권·상태 검증, NFR-001 | `test_p1_consent_and_context_validation`, `test_p1_item_state_rules` |
| P1 모델 장애 대체와 개인정보 필터 | `test_p1_rule_fallback_uses_task_and_sends_only_approved_context` |
| P1 입력 가드레일 | `test_p1_rejects_unsafe_question_before_storage` |
| 최근 100건 집계·대기 카테고리 분리 | `test_p1_history_is_bounded_and_aggregated` |
| 보류 항목·저축 목표 필드 검증, 상태·시각 보호, 게시물 초기 좋아요 | `test_rules.py` |
| 모델 취소와 저장 전·트랜잭션 중 타임아웃, 예약 해제 | `test_deadline_cancels_generation_and_releases_usage`, `test_deadline_blocks_late_storage_worker` |
| 서울 자정·월 경계 한도와 사용량 문서 ID 보완 | `test_current_quota_after_day_or_month_rollover`, `test_usage_document_id_is_added_to_legacy_usage_on_settle` |
| 빈도 제한 요청의 구매 이력 조회 방지 | `test_rate_limited_requests_skip_history_reads` |
| 제공자 사용량 누락·부분 누락과 실제 0 토큰의 구분 | `test_missing_usage_is_distinct_from_actual_zero` |
| 기존 상태의 Rules 쓰기 → 회고·인사이트 연결 | `test_legacy_rules_to_reflection_and_insight` |
| 신규·기존 데이터의 정수 값 double 금액과 잘못된 금액 배제 | `test_integral_double_amounts_in_new_schema`, `test_invalid_historical_amounts_are_not_used` |
| 닉네임 정규화·동시 선점·동시 변경·실패 원복·기존 인덱스 소유권 | `test_review_regressions.py`의 `test_nickname_*`, `test_concurrent_renames_leave_one_index_for_the_profile` |
| 프로필·닉네임 직접 쓰기 차단과 게시물 필수 필드·자료형·스냅샷 보호 | `test_profile_and_nickname_rules_protect_server_fields`, `test_post_*` |
| 게시물 닉네임 사칭 차단·프로필 미등록·인덱스 불일치·정규화·변경 후 이전 글 권한 | `test_post_nickname.py` |
| 구매 항목 updatedAt 검증과 기존 문서 보완 | `test_modern_wish_updated_at_is_required_and_can_backfill_old_document` |
| 동의 agreedAt 저장·이전 응답 재생·철회 상태 유지 | `test_consent_uses_agreed_at_and_preserves_legacy_replay` |
| 문서의 조회별 collection·collection-group 인덱스 정의 | `test_required_indexes_cover_documented_query_scopes` |
| 실제 SDK의 Luna HTTP 요청·추론 비활성·strict JSON·토큰·비용, 거절·잘림·오류·타임아웃 폴백 | `test_openai_luna.py` |
| VAL-G01·G02: 일반 구매 질문·일반 조언 출력 허용, 불필요한 폴백 방지 | `test_normal_purchase_professional_context_is_allowed`, `test_output_allows_purchase_advice_but_rejects_professional_instruction`, `test_p1_fixed_route_metadata_is_saved_without_routing_failure` |
| VAL-G03: 상품·이유의 전문 분야 오탐 완화와 명시적 전문 요청 차단, 절단 전 검사·마스킹 | `test_selected_item_guardrail_context_and_reservation`, `test_selected_context_checks_full_value_before_truncating`, `test_private_text_is_masked_before_clipping_and_normalized` |
| VAL-H01: 과거 문구 제외·안전 집계 유지, 선택 항목은 엄격 차단 | `test_unsafe_history_snippets_are_omitted_without_losing_aggregates` |
| VAL-R01·R02: 비코칭 역할 고정·Jev 미호출·실패 미집계, 코칭 3역할·clarify 유지 | `test_noncoaching_skips_jev_and_preserves_normal_route`, `test_coaching_preserves_jev_roles_and_clarification`, `test_p1_fixed_route_metadata_is_saved_without_routing_failure` |
| VAL-T01: 실제 그래프 실행 중 전체 마감 취소·504·예약 해제 | `test_total_deadline_cancels_real_graph_before_rule_success` |
| VAL-S01: 인증·본문 검증 후 위험 질문의 전용 안내·외부 호출·저장·사용량 없음 | `test_crisis_has_supportive_error_without_storage_or_model`, `test_crisis_needs_no_consent_and_creates_no_firestore_records` |
| 네 과업의 최종 규칙 응답 안전성 | `test_all_rule_templates_pass_output_guardrail` |
| 리뷰 1: 한국어 조사·문장부호가 붙은 이메일의 입력·출력·저장 마스킹 | `test_review_five_fixes.py`의 `test_email_*` |
| 리뷰 2~4: 명시적 위험 계획·전문 자문 수식어 차단, 예방 도서 구매 허용, 안전 문구 뒤 위험 요청 차단 | `test_review_five_fixes.py`의 `test_explicit_crisis_*`, `test_professional_*`, `test_prevention_*`, `test_blocked_intent_*` |
| 리뷰 5: 공용 예산 동시 선점·사용자 간 공유·월 경계·실패 호출 보수 계상·원장 장애·Rules·마감·사용자 삭제 독립성 | `test_service_budget.py` |
| 재리뷰 1: 복합 부정·별도 위험 문장 차단, 완결된 단순 부정 허용, 네 과업의 저장·예산 미접근 | `test_review_three_fixes.py`의 `test_complex_negation_*`, `test_complete_simple_denials_*` |
| 재리뷰 2: 탈퇴와 전체 삭제의 준비·완료 경쟁, pending 상태의 운영 기록 차단, 동의 철회 후 삭제 유지 | `test_review_three_fixes.py`의 `test_inflight_ai_deletion_*`, `test_deletion_pending_*`, `test_ai_deletion_still_works_*` |
| 재리뷰 3: 구버전·동시 호출의 중앙 한도 준수, 거절 시 축소 커밋, 관리자 명령·예상 한도 검증 | `test_review_three_fixes.py`의 예산 관련 테스트 |
| 출력 링크 대소문자·모든 Advice 필드 차단, 실제 SDK의 출력 거절과 제공자·규칙 폴백 저장 | `test_review_two_fixes.py`의 `test_http_links_*`, `test_sdk_link_*`, `test_link_fallback_*` |
| 실제 SDK 잘림 예외의 토큰·비용 보존, 사용량 누락·부분 누락·0 구분, 원문 비저장, 공용 예산·응답 재생 | `test_review_two_fixes.py`의 `test_truncated_sdk_*`, `test_actual_sdk_truncation_*` |
| HTTP 200의 JSON 파싱 실패·빈 choices, 네 과업의 Claude·규칙 폴백·완료 저장·원자적 사용자 정산·공용 비용 보존·동일 ID 재생·원문 미노출 | `test_openai_response_parsing.py` |
| 추가 개인정보·정상 가격/모델번호 구분, 전 과업의 전송·질문/피드백 저장·원래 입력 멱등성, 출력 폐기·폴백 | `test_privacy_expansion.py` |
| 본문 바이트·chunk·Content-Length 우회·중단·경계값·원문 미노출, 인증/Firestore 전 거절과 Swagger 413 | `test_body_limit.py` |
| 이메일 비일치 입력 처리 시간, 저장 맥락 처리 상한·초과 시 무기록, 안전 집계 유지, 지번 전체 마스킹·출력 거절·저장·재생 | `test_privacy_review_fixes.py` |
| 전체 삭제·지연 선점 경쟁, 지연 결과 예약 해제, 새 요청 유지, 삭제 키 역전·부분 실패·운영 문서 권한 | `test_deletion_and_pressure.py`의 삭제 관련 테스트 |
| 모든 Advice 필드의 구매 강요 차단·정상 판단 문구 허용, Claude·규칙 폴백과 저장·사용자 차감·공용 예산 | `test_deletion_and_pressure.py`의 `test_purchase_*`, `test_pressure_output_*` |

리뷰 회귀 테스트는 P1 결정 사유·금액·이전 질문, 100건 이후 부분 삭제·재시도, 작성자·좋아요 Rules, 탈퇴 중간 실패·재실행과 토큰 거절, 동일 요청 동시 선점·lease 소진·빈도 제한, 만료 작업을 검증합니다. `test_providers.py`는 Jev 응답 파싱·신뢰도·타임아웃, OpenAI 스키마 오류·토큰 보존, 모델 장애 폴백·비용 계산, Circuit Breaker 복구를 검증합니다. 외부 AI 응답에는 모의 데이터를 사용합니다.

로컬 Auth·Firestore 에뮬레이터에서 Luna와 P1 회귀 테스트를 포함한 전체 테스트를 실행합니다. 테스트에는 백엔드의 `firebase.json`과 `deploy/firestore.rules`를 사용하며 외부 AI는 모의 응답으로 대체합니다. 최신 실행 결과는 아래 개발 변경 기록에 기록합니다.

`tests/conftest.py`는 기존 제공자·SDK 격리 테스트가 실제 공용 원장을 사용하지 않도록 예산을 비활성화합니다. `test_service_budget.py`는 예산을 명시적으로 활성화하고 실제 로컬 Firestore 트랜잭션·인증·Rules로 검증합니다.

이전 리뷰에서는 Docker 빌드·컨테이너 `/health`·OpenAPI·런타임 패키지 호환성을 확인했습니다. **이번 백엔드 개선 작업에서는 Docker를 실행하지 않았습니다.** 클라우드 배포와 운영 Rules 적용도 수행하지 않았습니다.

## 개발 변경 기록

API, Firestore 필드, 환경 변수, 실행·테스트·배포 절차를 변경할 때는 관련 코드와 함께 이 README의 해당 항목을 갱신합니다.

- Luna: 기존 설정을 유지한 SDK·모의 HTTP 호환성 16개 재검증. 유료 실호출 없음.
- P1: 비코칭 역할 고정과 Jev 생략, 위험 질문의 전용 안전 안내, 전문 분야 단어 오탐 완화, 과거 위험 문구 제외, 전체 문자열 마스킹 후 절단, 최종 규칙 응답 안전 검사 반영.
- 이전 P1 검증: 로컬 Firebase Auth·Firestore 에뮬레이터에서 `215 passed`를 확인했습니다.
- 리뷰 5건 반영: 한국어 이메일 경계, 위험 계획·전문 자문 수식어 차단, 예방 구매 오탐, 서버 공용 월간 AI 예산을 수정·구현했습니다. 새 운영 원장은 사용자 API·DB 응답 및 사용량 계약과 분리하고 기존 폴백·오류 코드·상태를 유지합니다. `.env.example`에도 예산·필수 단가 설정을 반영했습니다.
- 이전 5건 검증: 회귀 테스트 59개를 추가하고 로컬 Firebase Auth·Firestore 에뮬레이터에서 `274 passed`를 확인했습니다.
- 재리뷰 3건 반영: 복합 부정의 위험 의도 보존, 삭제 트랜잭션의 탈퇴 재확인, 공용 예산 자동 하향·관리자 증액 분리와 거절 시 하향 커밋을 반영했습니다. 사용자 API·Advice 스키마·동의 철회 후 삭제 정책을 유지하며 기존 `403 FORBIDDEN`을 사용합니다. 공용 예산 증액 CLI와 `.env.example` 설명을 추가했습니다.
- 이전 3건 검증: 회귀 테스트 40개를 추가하고 로컬 Firebase Auth·Firestore 에뮬레이터에서 `314 passed`를 확인했습니다.
- 리뷰 2건 반영: 출력 HTTP(S) 링크를 대소문자 구분 없이 차단하고, OpenAI SDK 잘림 예외에서도 제공된 사용량을 보존합니다. 기존 Advice·폴백 사유·최종 제공자에 따른 사용자 차감·공용 예산 정책을 유지합니다. 새 설정이나 API·DB 스키마 변경은 없습니다.
- 이전 2건 검증: 회귀 테스트 27개를 추가하고 로컬 Firebase Auth·Firestore 에뮬레이터에서 **전체 `341 passed`**, 건너뜀 0개를 확인했습니다. 실제 LangChain·OpenAI SDK를 모의 HTTP 전송에 연결해 잘림 예외의 토큰·비용·Firestore 저장·응답 재생과 원문 비저장을 검증했습니다. Ruff 검사·45개 파일 포맷 검사·`git diff --check` 통과. 초기 실행에서 기존 동시성 테스트의 일시적 트랜잭션 재시도 소진을 한 번 관찰했으며, 분리 실행과 최종 전체 재실행에서 통과했습니다. 에뮬레이터는 종료했고 Docker 실행·유료 AI 호출·클라우드 배포는 수행하지 않았습니다.
- 닉네임 사칭 수정: 새 게시물의 이름을 서버 프로필 및 본인 소유 `nicknames` 인덱스와 대조합니다. 프로필·닉네임 미등록 시 등록 API를 먼저 사용하도록 정하고, 닉네임 변경 후 기존 게시물의 스냅샷·수정·삭제·좋아요 권한을 유지합니다. 기존 게시물 필드 검증 테스트도 정상 등록된 작성자로 실행하도록 보완했습니다.
- 이전 닉네임 검증: 회귀 테스트 **19개 추가**, 로컬 Firebase Auth·Firestore 에뮬레이터에서 **전체 `360 passed`**, 건너뜀 0개를 확인했습니다. 다른 사용자·미등록 이름 사칭, 미등록·잘못된 프로필, 인덱스 누락·다른 소유자·소유권 손상, 등록 후 작성, 정규화된 이름, 변경·재사용 후 스냅샷과 기존 글 권한을 검증했습니다. Ruff 검사·46개 파일 포맷 검사·`git diff --check` 통과. 에뮬레이터는 종료했으며 Docker 실행·유료 AI 호출·클라우드 배포·운영 Rules 적용은 수행하지 않았습니다.
- 삭제·강요 출력 2건 수정: 전체 삭제의 서버 전용 기준 시각을 선점·완료 트랜잭션에서 검증해 삭제 후 지연 저장을 차단합니다. 이전 삭제 키·부분 실패·이후 새 요청·usage 보존 정책을 유지합니다. 구매 강요 동의어·명령형을 보완하고 판단 질문·선택권 문구는 허용하며 기존 Claude·규칙 폴백과 사용자 차감·공용 비용 정책을 유지합니다.
- 이전 삭제·강요 검증: 회귀 테스트 **38개 추가**, 로컬 Firebase Auth·Firestore 에뮬레이터에서 **전체 `398 passed`**, 건너뜀 0개를 확인했습니다. 선점 전·맥락 조회 중 삭제, 지연 결과의 예약 해제, 삭제 키 재생·역전·부분 실패·권한, 모든 Advice 필드의 강요 표현과 정상 문구, Claude·규칙 응답의 저장·차감·공용 예산·결과 재생을 검증했습니다. Ruff 검사·47개 파일 포맷 검사·`git diff --check` 통과. 에뮬레이터는 종료했으며 Docker 실행·유료 AI 호출·클라우드 배포·운영 Rules 적용은 수행하지 않았습니다.
- 개인정보·본문 제한 반영: 공통 `core/privacy.py`에서 주민번호·문맥이 있는 계좌·한국 주소를 마스킹하고 동일 기준으로 출력을 폐기합니다. 질문·맥락·피드백 저장에 적용하며 기존 전화·카드 탐지와 원래 입력 기준의 멱등성을 유지합니다. `api/body_limit.py`는 실제 수신 바이트를 제한하며 `API_MAX_BODY_BYTES` 기본값은 64KiB입니다. 초과 시 인증·JSON·저장 전에 `413 PAYLOAD_TOO_LARGE`를 반환합니다. 보완 API 계약·Swagger·`.env.example`·테스트 매핑을 함께 갱신했습니다.
- 이전 개인정보·본문 제한 검증: 회귀 테스트 **90개 추가**, 로컬 Firebase Auth·Firestore 에뮬레이터에서 **전체 `488 passed`**, 건너뜀 0개를 확인했습니다. 정상 가격·모델번호, 추가 개인정보·기존 전화/카드 탐지, 네 과업의 전송·저장·피드백·멱등성·출력 폴백, 본문 경계값·UTF-8·chunked·Content-Length 우회·연결 중단·원문 미노출·저장 미발생·Swagger 계약을 검증했습니다. Ruff 검사·51개 파일 포맷 검사·`git diff --check` 통과. 에뮬레이터는 종료했으며 당시 구현·회귀 검증에서는 Docker·유료 AI 호출·클라우드 배포·운영 Rules 적용을 수행하지 않았습니다.
- 개인정보 재리뷰 2건 수정: 이메일 후보의 반복 탐색을 제거하고 저장 문자열의 처리 상한을 16,384자로 정했습니다. 직접 선택 항목의 초과 값은 `422 INVALID_INPUT`으로 거절하고 과거 집계에서는 초과 문구만 제외합니다. 도로명보다 지번을 먼저 판정해 `종로1가` 주소의 번지·동·호수 잔존을 막습니다. 기존 API·DB 필드, 검사·마스킹 후 절단, 원래 입력 기준 멱등성과 사용량 정책을 유지하며 보완 계약·README·회귀 테스트를 함께 갱신했습니다.
- 이전 개인정보 재리뷰 검증: 회귀 테스트 **55개 추가**, 로컬 Firebase Auth·Firestore 에뮬레이터에서 **전체 `543 passed`**, 건너뜀 0개를 확인했습니다. 131,072자 이메일 후보의 별도 프로세스 시간 상한, 정규화 전 원본 길이 거절, 16,384자 경계값, 네 과업의 초과 요청 무기록·무호출, 안전한 과거 집계 유지, 지번·기존 도로명 전체 마스킹과 질문·피드백 저장·결과 재생·원래 입력 충돌을 검증했습니다. 동일 PC의 단건 참고 측정에서 32,000자 `a-` 반복 문자열의 마스킹은 이전 약 2.7초에서 약 8ms로 줄었습니다. Ruff 검사·54개 파일 포맷 검사·`git diff --check` 통과. 검증용 에뮬레이터는 종료했으며 당시 Docker·유료 AI 호출·클라우드 배포·운영 Rules 적용은 수행하지 않았습니다.
- OpenAI 응답 파싱 폴백 수정: HTTP 200의 잘못된 JSON·빈 choices에서 발생한 SDK 파싱 예외를 정규화해 기존 `openai_schema_invalid`로 Claude → 규칙 응답을 이어갑니다. 외부 응답 파싱 구간에만 예외 처리를 추가하고 실제 호출의 실패·공용 비용 메타데이터, 최종 제공자별 사용자 정산, 완료 결과 재생을 유지합니다. API·DB 필드·설정·의존성 변경 없이 실제 SDK와 모의 HTTP 전송을 사용하는 회귀 테스트를 추가했습니다.
- 최신 검증: 회귀 테스트 **24개 추가**, 로컬 Firebase Auth·Firestore 에뮬레이터에서 **전체 `567 passed`**, 건너뜀 0개를 확인했습니다. 네 과업에서 잘못된 HTTP JSON·빈 choices의 Claude 전환과 Claude 장애 시 규칙 응답, completed 저장, 실패 호출·미관측 토큰 메타데이터, 공용 비용 배정 유지, 최종 제공자 기준 사용자 정산과 예약 해제, 동일 요청 ID 재생·추가 호출/차감 방지, 응답 원문 미노출을 검증했습니다. Ruff 검사·55개 파일 포맷 검사·`git diff --check` 통과. 검증용 에뮬레이터는 종료했으며 Docker·유료 AI 호출·클라우드 배포·운영 Rules 적용은 수행하지 않았습니다.
- 독립 전문 Agent·자율 협업·출력 변환·외부 사실 검증·P2 기능은 후속 범위입니다. 이번 작업은 백엔드 코드·테스트·문서만 변경합니다.

백엔드의 `.gitignore`는 가상환경, 실제 환경 변수·인증 파일, 테스트 캐시, 빌드 결과물을 제외합니다.
`.env.example`과 `uv.lock`은 팀의 환경 설정과 의존성 재현을 위해 커밋합니다.
`.env.example`에서 변수의 역할과 기본값을, `.dockerignore`에서 이미지 빌드에 전달하지 않는
파일을 확인할 수 있습니다. `Dockerfile`에는 Python 런타임, 패키지 설치, Uvicorn 시작 단계를 정리했습니다.

---

<div align="center">

Made with 💜 for a more thoughtful purchase.

</div>
