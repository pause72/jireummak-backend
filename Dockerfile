# 지름막 FastAPI 백엔드 · 컨테이너 이미지

# ── 1. 런타임 ────────────────────────────────────────────
# Python 3.12 slim 이미지에서 FastAPI와 AI 에이전트를 실행합니다.
FROM python:3.12-slim

# PYTHONDONTWRITEBYTECODE는 실행 중 .pyc 파일 생성을 막습니다.
# PYTHONUNBUFFERED는 Uvicorn 로그를 지연 없이 표준 출력으로 보냅니다.
# PORT는 컨테이너 기본 포트이며 Cloud Run에서 주입하는 값을 사용할 수 있습니다.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:${PATH}" \
    PORT=8080

# ── 2. 애플리케이션 설치 ─────────────────────────────────
# 패키지 정의와 README를 먼저 복사하고 실제 실행 코드는 src/에서 가져옵니다.
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src

# uv 버전을 고정하고 잠금 파일과 프로젝트 정의가 일치할 때만 런타임을 설치합니다.
RUN pip install --no-cache-dir uv==0.12.5 \
    && uv sync --locked --no-dev --no-editable --python /usr/local/bin/python

# ── 3. 서버 시작 ─────────────────────────────────────────
# EXPOSE는 이미지의 기본 수신 포트를 기록합니다.
EXPOSE 8080

# 실행 시점의 PORT를 사용하고 컨테이너 밖에서도 요청을 받을 수 있게 바인딩합니다.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
