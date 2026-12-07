"""Purchase-pause coaching graph; each request selects one specialist."""

from typing import Literal, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.config import get_settings


class Advice(BaseModel):
    summary: str
    questions: list[str] = Field(default_factory=list, max_length=3)
    buy_reasons: list[str] = Field(default_factory=list, max_length=3)
    resist_reasons: list[str] = Field(default_factory=list, max_length=3)
    action: str


class Route(BaseModel):
    specialist: Literal["reflection", "alternative", "encouragement"]


class State(TypedDict):
    context: str
    specialist: str
    advice: dict


def model() -> ChatOpenAI:
    settings = get_settings()
    return ChatOpenAI(model=settings.openai_model, api_key=settings.openai_api_key, temperature=0.3)


def route(state: State) -> dict:
    result = (
        model()
        .with_structured_output(Route)
        .invoke(
            [
                SystemMessage(
                    content="Choose reflection for purchase decisions, "
                    "alternative for alternatives, "
                    "or encouragement for emotional support during the 72-hour wait."
                ),
                HumanMessage(content=state["context"]),
            ]
        )
    )
    return {"specialist": result.specialist}


def coach(state: State) -> dict:
    result = (
        model()
        .with_structured_output(Advice)
        .invoke(
            [
                SystemMessage(
                    content="You are a Korean purchase-pause coach for Jireummak. "
                    "Help users reflect without guilt or pressure. Do not invent facts. "
                    f"Your specialty is {state['specialist']}. Answer concisely in Korean."
                ),
                HumanMessage(content=state["context"]),
            ]
        )
    )
    return {"advice": result.model_dump()}


def build_graph():
    graph = StateGraph(State)
    graph.add_node("router", route)
    graph.add_node("reflection", coach)
    graph.add_node("alternative", coach)
    graph.add_node("encouragement", coach)
    graph.add_edge(START, "router")
    graph.add_conditional_edges(
        "router",
        lambda state: state["specialist"],
        {
            "reflection": "reflection",
            "alternative": "alternative",
            "encouragement": "encouragement",
        },
    )
    for name in ("reflection", "alternative", "encouragement"):
        graph.add_edge(name, END)
    return graph.compile()


graph = build_graph()
