"""Demonstrate required DB queries and prove double-booking prevention works."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice_agent.config import get_settings
from voice_agent.db import DuplicateSlotError, create_stores
from voice_agent.agents.decision_agent import fill_waitlist_slots
from voice_agent.graph import build_voice_agent_graph
from voice_agent.rag import KnowledgeBaseRAG
from voice_agent.runner import load_json, run_single_interaction


def main() -> None:
    settings = get_settings()
    seed_data = load_json(settings.seed_data_path)
    calls = load_json(settings.simulated_calls_path)
    relational, documents = create_stores(settings)
    try:
        relational.init_schema()
        relational.seed(seed_data, settings.service_date, reset=True)
        documents.reset()
        graph = build_voice_agent_graph(settings, relational, rag=KnowledgeBaseRAG(settings))

        for idx, item in enumerate(calls, start=1):
            run_single_interaction(
                graph=graph,
                relational=relational,
                documents=documents,
                visit_id=item["visit_id"],
                answered=item["answered"],
                dtmf_input=item["dtmf_input"],
                customer_message=item["customer_message"],
                call_id=f"CALL-DEMO-{idx:02d}",
            )
        fill_waitlist_slots(relational, settings.service_date)

        print(f"=== 1. Relational Schedule by Technician ({settings.db_backend}) ===")
        schedule = relational.get_final_schedule_by_technician(settings.service_date)
        for row in schedule:
            print(
                f"  {row['technician_id']} ({row['technician_name']}) | {row['time_slot']} | "
                f"{row['entry_type']:17s} | {row['booking_ref']} | {row['customer_name']} ({row['appliance_type']})"
            )

        print("\n=== 2. Double-Booking Constraint Proof (Must Reject Duplicate) ===")
        first = schedule[0]
        try:
            relational.book_final_schedule(
                {
                    "service_date": settings.service_date,
                    "technician_id": first["technician_id"],
                    "time_slot": first["time_slot"],
                    "visit_id": "VIS-009",
                    "waitlist_id": None,
                    "customer_id": "CUST-009",
                    "appliance_type": "AC",
                    "entry_type": "confirmed",
                    "decision_reason": "Intentional duplicate slot test",
                }
            )
            print("  ERROR: Duplicate booking was unexpectedly allowed!")
            sys.exit(1)
        except DuplicateSlotError as exc:
            print(f"  BLOCKED AS EXPECTED -> {exc}")

        print("\n=== 3. MongoDB Query: Cases Sent to a Human ===")
        handoffs = documents.find_human_handoffs()
        for h in handoffs:
            print(
                f"  {h['visit_id']} | {h['handoff_priority']} | {h['handoff_category']:22s} | {h['decision_reason']}"
            )

        print("\n=== 4. MongoDB Sample Saved Document ===")
        sample = documents.get_sample_document("CALL-DEMO-08") or documents.get_sample_document()
        print(json.dumps(sample, indent=2, ensure_ascii=False))
    finally:
        relational.close()
        documents.close()


if __name__ == "__main__":
    main()
