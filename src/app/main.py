from fastapi import FastAPI

from app.api import router
from app.config import get_settings

app = FastAPI(title="Jireummak Backend", version="0.1.0")
app.include_router(router)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "environment": get_settings().app_env}
