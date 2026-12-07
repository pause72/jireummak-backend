import json
from functools import lru_cache
from typing import Annotated

import firebase_admin
from fastapi import APIRouter, Depends, Header, HTTPException
from firebase_admin import auth
from pydantic import BaseModel, Field

from app.agents.graph import Advice, graph
from app.config import get_settings

router = APIRouter(prefix="/v1")


class WishItem(BaseModel):
    id: str | None = None
    name: str = Field(min_length=1, max_length=120)
    price: float | None = Field(default=None, ge=0)
    category: str | None = None
    reason: str | None = Field(default=None, max_length=1000)


class AdviceRequest(BaseModel):
    wishItem: WishItem
    userMessage: str | None = Field(default=None, max_length=2000)


@lru_cache
def firebase_app():
    try:
        return firebase_admin.get_app()
    except ValueError:
        return firebase_admin.initialize_app(
            options={"projectId": get_settings().firebase_project_id}
        )


def current_user(authorization: Annotated[str | None, Header()] = None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Firebase ID token required")
    try:
        return auth.verify_id_token(authorization[7:], app=firebase_app())["uid"]
    except (auth.InvalidIdTokenError, ValueError) as error:
        raise HTTPException(status_code=401, detail="Invalid Firebase ID token") from error


@router.post("/agent/advice", response_model=Advice)
def advice(request: AdviceRequest, user_id: Annotated[str, Depends(current_user)]) -> Advice:
    if not get_settings().openai_api_key:
        raise HTTPException(status_code=503, detail="OpenAI API key is not configured")
    context = json.dumps(request.model_dump(), ensure_ascii=False)
    result = graph.invoke({"context": context})
    return Advice.model_validate(result["advice"])
