"""Orchestrates batch simulations, individual test cases, and dual-database persistence."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from voice_agent.agents.decision_agent import fill_waitlist_slots
from voice_agent.config import Settings
from voice_agent.db import create_stores
from voice_agent.db.base import DocumentStore, RelationalStore
from voice_agent.graph import build_voice_agent_graph
from voice_agent.rag import KnowledgeBaseRAG


def load_json(path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def persist_run_to_databases(
    *,
    final_state: dict[str, Any],
    relational: RelationalStore,
    documents: DocumentStore,
) -> str:
    """Persist call response to PostgreSQL and transcript/JSON/decision log to MongoDB."""
    call_id = final_state["call_id"]
    visit_id = final_state["visit_id"]
    customer_id = final_state["customer_id"]
    calling = final_state.get("calling_result") or {}
    extracted = final_state.get("extracted_details")
    rag = final_state.get("rag_result")
    decision = final_state.get("decision_result") or {}
    now = datetime.now(timezone.utc).isoformat()

    transcript_doc = {
        "call_id": call_id,
        "run_id": final_state.get("run_id"),
        "visit_id": visit_id,
        "customer_id": customer_id,
        "service_date": final_state.get("service_date"),
        "turns": final_state.get("transcript", []),
        "created_at": now,
    }

    extracted_doc = (
        {
            "call_id": call_id,
            "visit_id": visit_id,
            "customer_id": customer_id,
            "raw_message": final_state.get("customer_message", ""),
            "extracted": extracted,
            "rag_result": rag,
            "created_at": now,
        }
        if extracted is not None
        else None
    )

    decision_doc = {
        "call_id": call_id,
        "run_id": final_state.get("run_id"),
        "visit_id": visit_id,
        "customer_id": customer_id,
        "customer_name": final_state.get("customer_name"),
        "service_date": final_state.get("service_date"),
        "appliance_type": final_state.get("appliance_type"),
        "call_outcome": final_state.get("call_outcome"),
        "decision_status": decision.get("decision_status"),
        "assigned_technician_id": decision.get("assigned_technician_id"),
        "assigned_slot": decision.get("assigned_slot"),
        "slot_freed": decision.get("slot_freed", False),
        "human_handoff": bool(final_state.get("human_handoff", False)),
        "handoff_priority": decision.get("handoff_priority"),
        "handoff_category": decision.get("handoff_category"),
        "handoff_ticket": final_state.get("handoff_ticket"),
        "rag_answered": rag.get("answered") if rag else None,
        "decision_reason": decision.get("decision_reason"),
        "audit_events": final_state.get("audit_events", []),
        "created_at": now,
    }

    mongo_ref = documents.save_call_record(
        transcript_doc=transcript_doc,
        extracted_doc=extracted_doc,
        decision_doc=decision_doc,
    )

    # Record every call outcome (including no_answer, wrong_key, dnd_opt_out) in PostgreSQL.
    outcome = decision.get("decision_status")
    call_outcome = "dnd_opt_out" if outcome == "dnd_opt_out" else calling.get("call_outcome", "no_answer")
    relational.record_call_response(
        {
            "call_id": call_id,
            "visit_id": visit_id,
            "customer_id": customer_id,
            "answered": bool(calling.get("answered", False)),
            "raw_dtmf_input": calling.get("raw_dtmf_input"),
            "call_outcome": call_outcome,
            "attempt_number": final_state.get("attempt_number", 1),
            "agent_reply": final_state.get("final_message", ""),
            "mongo_log_ref": mongo_ref,
        }
    )
    return mongo_ref


def run_single_interaction(
    *,
    graph,
    relational: RelationalStore,
    documents: DocumentStore,
    visit_id: str,
    answered: bool,
    dtmf_input: str | None,
    customer_message: str,
    run_id: str | None = None,
    call_id: str | None = None,
    tags: list[str] | None = None,
    inject_failure: str | None = None,
) -> dict[str, Any]:
    """Run one customer visit through the full LangGraph workflow and persist results."""
    visit = relational.get_visit(visit_id)
    if not visit:
        raise ValueError(f"Unknown visit_id: {visit_id}")

    rid = run_id or f"run-{uuid.uuid4().hex[:8]}"
    cid = call_id or f"CALL-{visit_id}-{uuid.uuid4().hex[:6]}"
    initial_state = {
        "run_id": rid,
        "call_id": cid,
        "service_date": visit["service_date"],
        "visit_id": visit["visit_id"],
        "customer_id": visit["customer_id"],
        "customer_name": visit["customer_name"],
        "customer_phone": visit["customer_phone"],
        "appliance_type": visit["appliance_type"],
        "scheduled_slot": visit["scheduled_slot"],
        "assigned_technician_id": visit["assigned_technician_id"],
        "attempt_number": 1,
        "customer_dnd_active": bool(visit.get("do_not_call", False)),
        "answered": answered,
        "dtmf_input": dtmf_input,
        "customer_message": customer_message,
        "inject_failure": inject_failure,
        "transcript": [],
        "audit_events": [],
    }
    config = {
        "run_name": f"voice-agent:{visit_id}",
        "tags": tags or ["voice-agent", f"visit:{visit_id}"],
        "metadata": {
            "visit_id": visit_id,
            "customer_id": visit["customer_id"],
            "service_date": visit["service_date"],
            "call_id": cid,
        },
    }
    final_state = graph.invoke(initial_state, config=config)
    persist_run_to_databases(final_state=final_state, relational=relational, documents=documents)
    return final_state


def run_batch_simulation(settings: Settings) -> dict[str, Any]:
    """Seed fresh data, simulate all 10 tomorrow visits, fill waiting list, return full report."""
    seed_data = load_json(settings.seed_data_path)
    calls = load_json(settings.simulated_calls_path)
    relational, documents = create_stores(settings)
    relational.init_schema()
    relational.seed(seed_data, settings.service_date, reset=True)
    documents.reset()

    rag = KnowledgeBaseRAG(settings)
    graph = build_voice_agent_graph(settings, relational, rag=rag)
    run_id = f"batch-{uuid.uuid4().hex[:8]}"

    call_results: list[dict[str, Any]] = []
    try:
        for idx, item in enumerate(calls, start=1):
            final_state = run_single_interaction(
                graph=graph,
                relational=relational,
                documents=documents,
                visit_id=item["visit_id"],
                answered=item["answered"],
                dtmf_input=item["dtmf_input"],
                customer_message=item["customer_message"],
                run_id=run_id,
                call_id=f"CALL-{item['visit_id']}-{idx:02d}",
                tags=["batch-simulation", item["visit_id"]],
            )
            decision = final_state.get("decision_result") or {}
            call_results.append(
                {
                    "visit_id": item["visit_id"],
                    "description": item["description"],
                    "customer_name": final_state["customer_name"],
                    "appliance_type": final_state["appliance_type"],
                    "initial_slot": final_state["scheduled_slot"],
                    "dtmf_input": item["dtmf_input"],
                    "answered": item["answered"],
                    "call_outcome": final_state.get("call_outcome"),
                    "decision_status": decision.get("decision_status"),
                    "assigned_technician_id": decision.get("assigned_technician_id"),
                    "assigned_slot": decision.get("assigned_slot"),
                    "human_handoff": bool(final_state.get("human_handoff", False)),
                    "handoff_priority": decision.get("handoff_priority"),
                    "decision_reason": decision.get("decision_reason"),
                    "rag_answered": (final_state.get("rag_result") or {}).get("answered"),
                    "extracted_details": final_state.get("extracted_details"),
                    "final_message": final_state.get("final_message"),
                }
            )

        waitlist_outcomes = fill_waitlist_slots(relational, settings.service_date)
        final_schedule = relational.get_final_schedule_by_technician(settings.service_date)
        mongo_sample = documents.get_sample_document("CALL-VIS-008-08") or documents.get_sample_document()
        mongo_handoffs = documents.find_human_handoffs()

        return {
            "service_date": settings.service_date,
            "db_backend": settings.db_backend,
            "llm_provider": settings.llm_provider,
            "run_id": run_id,
            "call_results": call_results,
            "waitlist_outcomes": waitlist_outcomes,
            "final_schedule_by_technician": final_schedule,
            "mongo_sample_document": mongo_sample,
            "mongo_human_handoffs": mongo_handoffs,
        }
    finally:
        relational.close()
        documents.close()


REQUIRED_TEST_CASES: list[dict[str, Any]] = [
    {
        "case_number": 1,
        "title": "Presses 7 (Invalid DTMF key)",
        "visit_id": "VIS-006",
        "answered": True,
        "dtmf_input": "7",
        "customer_message": "",
    },
    {
        "case_number": 2,
        "title": "Does not answer",
        "visit_id": "VIS-007",
        "answered": False,
        "dtmf_input": None,
        "customer_message": "",
    },
    {
        "case_number": 3,
        "title": "Presses 1, then says 'Actually, I will not be home'",
        "visit_id": "VIS-004",
        "answered": True,
        "dtmf_input": "1",
        "customer_message": "Actually, I will not be home",
    },
    {
        "case_number": 4,
        "title": "Says 'Come sometime after lunch, maybe'",
        "visit_id": "VIS-009",
        "answered": True,
        "dtmf_input": "3",
        "customer_message": "Come sometime after lunch, maybe",
    },
    {
        "case_number": 5,
        "title": "Asks for a slot that is already full",
        "visit_id": "VIS-009",
        "answered": True,
        "dtmf_input": "3",
        "customer_message": "Please reschedule my AC check to 11 to 1 PM, near Koramangala BDA park.",
    },
    {
        "case_number": 6,
        "title": "Reports a burning smell from the appliance",
        "visit_id": "VIS-008",
        "answered": True,
        "dtmf_input": "1",
        "customer_message": "There is a burning smell coming from the microwave.",
    },
    {
        "case_number": 7,
        "title": "Asks 'How much will the repair cost?' (unknown to agent)",
        "visit_id": "VIS-005",
        "answered": True,
        "dtmf_input": "1",
        "customer_message": "AC is not cooling, near Indiranagar Metro. 11 to 1 PM works. How much will the repair cost?",
    },
    {
        "case_number": 8,
        "title": "Says 'Do not call me again'",
        "visit_id": "VIS-010",
        "answered": True,
        "dtmf_input": "1",
        "customer_message": "Do not call me again",
    },
]


def run_all_test_cases(settings: Settings) -> list[dict[str, Any]]:
    """Run each of the 8 required test cases cleanly against an isolated initial snapshot."""
    seed_data = load_json(settings.seed_data_path)
    rag = KnowledgeBaseRAG(settings)
    results: list[dict[str, Any]] = []

    for tc in REQUIRED_TEST_CASES:
        relational, documents = create_stores(settings)
        relational.init_schema()
        relational.seed(seed_data, settings.service_date, reset=True)
        documents.reset()
        graph = build_voice_agent_graph(settings, relational, rag=rag)
        try:
            final_state = run_single_interaction(
                graph=graph,
                relational=relational,
                documents=documents,
                visit_id=tc["visit_id"],
                answered=tc["answered"],
                dtmf_input=tc["dtmf_input"],
                customer_message=tc["customer_message"],
                run_id=f"tc-{tc['case_number']}",
                call_id=f"CALL-TC-{tc['case_number']:02d}",
                tags=["required-test-case", f"case-{tc['case_number']}"],
            )
            customer_after = relational.get_customer(final_state["customer_id"]) or {}
            visit_after = relational.get_visit(tc["visit_id"]) or {}
            decision = final_state.get("decision_result") or {}
            results.append(
                {
                    "case_number": tc["case_number"],
                    "title": tc["title"],
                    "visit_id": tc["visit_id"],
                    "input": {
                        "answered": tc["answered"],
                        "dtmf_input": tc["dtmf_input"],
                        "customer_message": tc["customer_message"],
                    },
                    "call_outcome": final_state.get("call_outcome"),
                    "decision_status": decision.get("decision_status"),
                    "db_visit_status": visit_after.get("status"),
                    "customer_dnd_after": customer_after.get("do_not_call"),
                    "slot_freed": decision.get("slot_freed"),
                    "human_handoff": bool(final_state.get("human_handoff", False)),
                    "handoff_priority": decision.get("handoff_priority"),
                    "handoff_category": decision.get("handoff_category"),
                    "alternative_slots": decision.get("alternative_slots") or [],
                    "decision_reason": decision.get("decision_reason"),
                    "rag_result": final_state.get("rag_result"),
                    "extracted_details": final_state.get("extracted_details"),
                    "handoff_ticket": final_state.get("handoff_ticket"),
                    "agent_reply": final_state.get("final_message"),
                }
            )
        finally:
            relational.close()
            documents.close()

    return results
