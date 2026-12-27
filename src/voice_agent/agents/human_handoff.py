"""Human handoff escalation node producing structured tickets for the operations desk."""

from __future__ import annotations

from typing import Any

from voice_agent.schemas import HumanHandoffTicket, VoiceAgentState

RECOMMENDED_ACTIONS = {
    "safety_hazard": "Call customer immediately, confirm appliance is unplugged, and dispatch emergency-certified technician.",
    "retracted_confirmation": "Send SMS/call to book a new date; original slot has been freed for waiting list.",
    "ambiguous_slot": "Call customer to lock an exact 2-hour slot before assigning a technician.",
    "slot_full": "Offer listed open slots or confirm next-day booking; do not override capacity.",
    "unknown_price": "Share technician diagnosis estimate / spare-part price quote after reviewing appliance issue.",
    "unknown_faq": "Answer customer's specific policy question manually and confirm booking.",
    "no_answer": "Trigger 2nd retry call / WhatsApp confirmation link before releasing or dispatching.",
    "wrong_key": "Call customer back briefly or send SMS buttons to confirm/cancel/reschedule.",
    "dnd_opt_out": "Audit DND compliance flag in CRM and confirm booking cancellation without further calls.",
    "slot_conflict_race": "Resolve concurrent slot conflict and offer nearest free technician.",
}


def run_human_handoff(state: VoiceAgentState) -> dict[str, Any]:
    """Create a prioritized escalation ticket for human operations review."""
    decision = state.get("decision_result") or {}
    category = decision.get("handoff_category") or "general_review"
    priority = decision.get("handoff_priority") or "P2_CLARIFY"

    ticket = HumanHandoffTicket(
        ticket_id=f"HND-{state['visit_id']}",
        visit_id=state["visit_id"],
        customer_id=state["customer_id"],
        customer_name=state.get("customer_name", "Customer"),
        priority=priority,
        category=category,
        summary=decision.get("decision_reason", "Escalated for human review."),
        recommended_action=RECOMMENDED_ACTIONS.get(category, "Review call log and contact customer."),
        customer_message_seen=(state.get("customer_message") or state.get("call_outcome") or ""),
        alternative_slots=decision.get("alternative_slots") or [],
    )
    return {
        "handoff_ticket": ticket.model_dump(),
        "human_handoff": True,
        "audit_events": [
            {
                "node": "human_handoff",
                "event": "ticket_created",
                "ticket_id": ticket.ticket_id,
                "priority": priority,
                "category": category,
            }
        ],
    }
