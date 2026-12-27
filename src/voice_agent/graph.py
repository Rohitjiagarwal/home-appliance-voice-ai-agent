"""LangGraph StateGraph connecting Calling, Detail, RAG, Decision, and Human Handoff nodes."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from voice_agent.agents.calling_agent import run_calling_agent
from voice_agent.agents.decision_agent import DecisionAgent
from voice_agent.agents.detail_agent import DetailAgent
from voice_agent.agents.human_handoff import run_human_handoff
from voice_agent.config import Settings
from voice_agent.db.base import RelationalStore
from voice_agent.rag import KnowledgeBaseRAG
from voice_agent.schemas import VoiceAgentState


def _route_after_calling(state: VoiceAgentState) -> str:
    return "detail_agent" if state.get("route_next") == "detail_agent" else "decision_agent"


def _route_after_detail(state: VoiceAgentState) -> str:
    return "rag_node" if state.get("route_next") == "rag_node" else "decision_agent"


def _route_after_decision(state: VoiceAgentState) -> str:
    return "human_handoff" if state.get("route_next") == "human_handoff" else END


def build_voice_agent_graph(
    settings: Settings,
    store: RelationalStore,
    rag: KnowledgeBaseRAG | None = None,
):
    """Compile and return the LangGraph StateGraph for the Voice AI repair agent."""
    detail_agent = DetailAgent(settings)
    rag_engine = rag or KnowledgeBaseRAG(settings)
    decision_agent = DecisionAgent(store)

    def rag_node(state: VoiceAgentState) -> dict[str, Any]:
        extracted = state.get("extracted_details") or {}
        question = (extracted.get("customer_question") or "").strip()
        if not question:
            return {"audit_events": [{"node": "rag_node", "event": "skipped_empty_question"}]}
        result = rag_engine.answer(question)
        return {
            "rag_result": result.model_dump(),
            "transcript": [{"speaker": "rag_lookup", "text": f"Q: {question} | Answered={result.answered} | A: {result.answer}"}],
            "audit_events": [
                {
                    "node": "rag_node",
                    "event": "rag_answered" if result.answered else "rag_abstained_handoff",
                    "question": question,
                    "top_score": result.top_score,
                    "sources": result.sources,
                    "escalate_to_human": result.escalate_to_human,
                }
            ],
        }

    workflow = StateGraph(VoiceAgentState)
    workflow.add_node("calling_agent", run_calling_agent)
    workflow.add_node("detail_agent", detail_agent)
    workflow.add_node("rag_node", rag_node)
    workflow.add_node("decision_agent", decision_agent)
    workflow.add_node("human_handoff", run_human_handoff)

    workflow.add_edge(START, "calling_agent")
    workflow.add_conditional_edges(
        "calling_agent",
        _route_after_calling,
        {
            "detail_agent": "detail_agent",
            "decision_agent": "decision_agent",
        },
    )
    workflow.add_conditional_edges(
        "detail_agent",
        _route_after_detail,
        {
            "rag_node": "rag_node",
            "decision_agent": "decision_agent",
        },
    )
    workflow.add_edge("rag_node", "decision_agent")
    workflow.add_conditional_edges(
        "decision_agent",
        _route_after_decision,
        {
            "human_handoff": "human_handoff",
            END: END,
        },
    )
    workflow.add_edge("human_handoff", END)

    return workflow.compile()
