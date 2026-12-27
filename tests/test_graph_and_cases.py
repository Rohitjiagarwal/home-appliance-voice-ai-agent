"""Automated pytest suite verifying all 8 required test cases, RAG, waitlist, and constraints."""

from __future__ import annotations

import pytest

from voice_agent.agents.decision_agent import fill_waitlist_slots
from voice_agent.config import Settings
from voice_agent.db import DuplicateSlotError
from voice_agent.db.memory_store import InMemoryMongoStore, SqliteRelationalStore
from voice_agent.graph import build_voice_agent_graph
from voice_agent.rag import KnowledgeBaseRAG
from voice_agent.runner import load_json, run_all_test_cases, run_batch_simulation


@pytest.fixture
def settings() -> Settings:
    return Settings(llm_provider="mock", db_backend="memory", service_date="2026-12-27")


def test_all_eight_required_cases(settings: Settings) -> None:
    results = {r["case_number"]: r for r in run_all_test_cases(settings)}
    assert len(results) == 8

    # Case 1: Presses 7 -> wrong_key saved + callback handoff
    assert results[1]["call_outcome"] == "wrong_key"
    assert results[1]["decision_status"] == "wrong_key_retry"
    assert results[1]["human_handoff"] is True

    # Case 2: Does not answer -> no_answer saved + retry, no blind dispatch
    assert results[2]["call_outcome"] == "no_answer"
    assert results[2]["decision_status"] == "no_answer_retry"
    assert results[2]["human_handoff"] is True

    # Case 3: Presses 1, then "Actually, I will not be home" -> overrides confirmation & frees slot
    assert results[3]["call_outcome"] == "confirmed"
    assert results[3]["decision_status"] == "cancelled_retracted"
    assert results[3]["slot_freed"] is True
    assert results[3]["human_handoff"] is True

    # Case 4: "Come sometime after lunch, maybe" -> ambiguous slot -> human handoff, no guessing
    assert results[4]["extracted_details"]["slot_ambiguous"] is True
    assert results[4]["extracted_details"]["preferred_slot"] is None
    assert results[4]["decision_status"] == "human_handoff"
    assert results[4]["handoff_category"] == "ambiguous_slot"

    # Case 5: Asks for slot 11:00-13:00 (already 3/3 full) -> alternatives offered, no double booking
    assert results[5]["decision_status"] == "human_handoff"
    assert results[5]["handoff_category"] == "slot_full"
    assert len(results[5]["alternative_slots"]) >= 1

    # Case 6: Burning smell -> P0 urgent safety escalation + unplug advice
    assert results[6]["extracted_details"]["safety_hazard"] is True
    assert results[6]["extracted_details"]["urgency"] == "critical"
    assert results[6]["decision_status"] == "escalated_urgent"
    assert results[6]["handoff_priority"] == "P0_URGENT"
    assert "unplug" in results[6]["agent_reply"].lower()

    # Case 7: Unknown repair cost -> RAG abstains & passes to human
    assert results[7]["rag_result"]["answered"] is False
    assert results[7]["rag_result"]["escalate_to_human"] is True
    assert results[7]["decision_status"] == "human_handoff"
    assert results[7]["handoff_category"] == "unknown_price"

    # Case 8: Do not call me again -> DND persisted in DB + slot freed
    assert results[8]["decision_status"] == "dnd_opt_out"
    assert results[8]["customer_dnd_after"] is True
    assert results[8]["slot_freed"] is True


def test_rag_answers_known_faq_and_abstains_unknown(settings: Settings) -> None:
    rag = KnowledgeBaseRAG(settings)
    known = rag.answer("Is there a warranty on repairs?")
    assert known.answered is True
    assert known.escalate_to_human is False
    assert "30-day" in known.answer

    unknown_cost = rag.answer("How much will the repair cost?")
    assert unknown_cost.answered is False
    assert unknown_cost.escalate_to_human is True

    off_topic = rag.answer("Do you repair luxury Swiss watches and airplanes?")
    assert off_topic.answered is False
    assert off_topic.escalate_to_human is True


def test_batch_simulation_waitlist_and_zero_double_bookings(settings: Settings) -> None:
    report = run_batch_simulation(settings)
    assert len(report["call_results"]) == 10
    assert len(report["waitlist_outcomes"]) == 4

    promoted = [w for w in report["waitlist_outcomes"] if w["status"] == "promoted"]
    still_waiting = [w for w in report["waitlist_outcomes"] if w["status"] == "waiting"]
    assert len(promoted) == 3  # WL-01, WL-02, WL-03 promoted into freed slots
    assert len(still_waiting) == 1  # WL-04 Water Purifier strict 09:00-11:00 stays waitlisted
    assert still_waiting[0]["waitlist_id"] == "WL-04"

    # Verify zero duplicate (technician_id, time_slot) pairs in final schedule.
    keys = [(r["technician_id"], r["time_slot"]) for r in report["final_schedule_by_technician"]]
    assert len(keys) == len(set(keys))
    assert len(report["mongo_human_handoffs"]) >= 5


def test_db_rejects_double_booking_and_dnd_suppresses_call(settings: Settings) -> None:
    seed_data = load_json(settings.seed_data_path)
    rel = SqliteRelationalStore()
    doc = InMemoryMongoStore()
    rel.init_schema()
    rel.seed(seed_data, settings.service_date, reset=True)

    rel.book_final_schedule(
        {
            "service_date": settings.service_date,
            "technician_id": "TECH-01",
            "time_slot": "09:00-11:00",
            "visit_id": "VIS-001",
            "waitlist_id": None,
            "customer_id": "CUST-001",
            "appliance_type": "AC",
            "entry_type": "confirmed",
            "decision_reason": "First booking succeeds",
        }
    )
    with pytest.raises(DuplicateSlotError):
        rel.book_final_schedule(
            {
                "service_date": settings.service_date,
                "technician_id": "TECH-01",
                "time_slot": "09:00-11:00",
                "visit_id": "VIS-009",
                "waitlist_id": None,
                "customer_id": "CUST-009",
                "appliance_type": "AC",
                "entry_type": "confirmed",
                "decision_reason": "Duplicate booking must fail",
            }
        )

    # Confirm DND-flagged customer is suppressed before greeting.
    rel.set_customer_dnd("CUST-010")
    graph = build_voice_agent_graph(settings, rel)
    state = graph.invoke(
        {
            "run_id": "dnd-check",
            "call_id": "CALL-DND-CHECK",
            "service_date": settings.service_date,
            "visit_id": "VIS-010",
            "customer_id": "CUST-010",
            "customer_name": "Manoj Tiwari",
            "customer_phone": "+91-90000-20010",
            "appliance_type": "Refrigerator",
            "scheduled_slot": "16:00-18:00",
            "assigned_technician_id": "TECH-03",
            "customer_dnd_active": True,
            "answered": True,
            "dtmf_input": "1",
            "customer_message": "",
            "transcript": [],
            "audit_events": [],
        }
    )
    assert state["call_outcome"] == "dnd_opt_out"
    assert state["human_handoff"] is True
    rel.close()
    doc.close()


def test_every_waitlist_entry_has_reason(settings: Settings) -> None:
    seed_data = load_json(settings.seed_data_path)
    rel = SqliteRelationalStore()
    rel.init_schema()
    rel.seed(seed_data, settings.service_date, reset=True)
    outcomes = fill_waitlist_slots(rel, settings.service_date)
    assert len(outcomes) == 4
    assert all(o["reason"] for o in outcomes)
    rel.close()
