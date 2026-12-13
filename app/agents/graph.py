from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app.agents.nodes import (
    classify_issue, diagnose, draft_response, human_review, investigate, route_for_review,
)
from app.agents.state import SupportState


def build_graph(checkpointer=None):
    """Production injects AsyncPostgresSaver; tests may use InMemorySaver."""
    workflow = StateGraph(SupportState)
    workflow.add_node("classify", classify_issue)
    workflow.add_node("investigate", investigate)
    workflow.add_node("diagnose", diagnose)
    workflow.add_node("human_review", human_review)
    workflow.add_node("draft_response", draft_response)
    workflow.add_edge(START, "classify")
    workflow.add_edge("classify", "investigate")
    workflow.add_edge("investigate", "diagnose")
    workflow.add_conditional_edges("diagnose", route_for_review, {
        "human_review": "human_review", "draft_response": "draft_response",
    })
    workflow.add_edge("human_review", "draft_response")
    workflow.add_edge("draft_response", END)
    return workflow.compile(checkpointer=checkpointer or InMemorySaver())
