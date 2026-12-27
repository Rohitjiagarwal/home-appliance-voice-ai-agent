"""Task 1: Calling Agent — IVR prompt, DTMF handling, no-answer, wrong-key, and DND checks."""

from __future__ import annotations

import re
from typing import Any

from voice_agent.schemas import STANDARD_GREETING, CallingResult, VoiceAgentState

DND_PATTERNS = (
    r"\bdo not call\b",
    r"\bdon'?t call\b",
    r"\bstop calling\b",
    r"\bnever call\b",
    r"\bremove my number\b",
    r"\bdnd\b",
    r"\bmat call\b",
    r"\bcall mat\b",
    r"\bdobara phone mat\b",
    r"कॉल मत",
    r"फोन मत",
    r"दोबारा कॉल मत",
)


def contains_dnd_request(text: str | None) -> bool:
    """Detect explicit opt-out / Do-Not-Call requests in English, Hindi, or Hinglish."""
    if not text:
        return False
    lower = text.lower()
    return any(re.search(pattern, lower) for pattern in DND_PATTERNS)


def run_calling_agent(state: VoiceAgentState) -> dict[str, Any]:
    """Execute the outbound confirmation call and classify the DTMF/response outcome."""
    customer_name = state.get("customer_name", "Customer")
    visit_id = state["visit_id"]
    slot = state["scheduled_slot"]
    answered = bool(state.get("answered", False))
    raw_dtmf = state.get("dtmf_input")
    clean_dtmf = str(raw_dtmf).strip() if raw_dtmf is not None else None
    early_message = (state.get("customer_message") or "").strip()

    transcript_turns: list[dict[str, Any]] = []
    audit: list[dict[str, Any]] = []

    # Guard: Never dial a customer already marked Do-Not-Call in PostgreSQL.
    if state.get("customer_dnd_active"):
        reply = "Suppressed outbound call because this customer is opted out (Do Not Call)."
        res = CallingResult(
            answered=False,
            raw_dtmf_input=None,
            call_outcome="dnd_opt_out",
            reply_message=reply,
            should_collect_details=False,
            free_slot=True,
        )
        return {
            "calling_result": res.model_dump(),
            "call_outcome": res.call_outcome,
            "route_next": "decision_agent",
            "final_message": reply,
            "transcript": [{"speaker": "system", "text": reply}],
            "audit_events": [{"node": "calling_agent", "event": "dnd_suppressed", "visit_id": visit_id}],
        }

    transcript_turns.append({"speaker": "agent", "text": f"Hello {customer_name}, {STANDARD_GREETING}"})

    # Immediate verbal DND refusal before pressing a valid DTMF key.
    if answered and clean_dtmf is None and contains_dnd_request(early_message):
        reply = (
            "I understand and apologize for the inconvenience. We have added your number to our "
            "Do Not Call list and will not call you again."
        )
        res = CallingResult(
            answered=True,
            raw_dtmf_input=None,
            call_outcome="dnd_opt_out",
            reply_message=reply,
            should_collect_details=False,
            free_slot=True,
        )
        transcript_turns.append({"speaker": "customer", "text": early_message})
        transcript_turns.append({"speaker": "agent", "text": reply})
        audit.append({"node": "calling_agent", "event": "dnd_opt_out_early", "visit_id": visit_id})
        return {
            "calling_result": res.model_dump(),
            "call_outcome": res.call_outcome,
            "route_next": "decision_agent",
            "final_message": reply,
            "transcript": transcript_turns,
            "audit_events": audit,
        }

    # Case: No answer / voicemail
    if not answered:
        reply = (
            f"No answer recorded for {visit_id} ({slot}). Leaving a follow-up SMS asking you to "
            "confirm before we dispatch a technician."
        )
        res = CallingResult(
            answered=False,
            raw_dtmf_input=None,
            call_outcome="no_answer",
            reply_message=reply,
            should_collect_details=False,
            retry_required=True,
            free_slot=False,
        )
        transcript_turns.append({"speaker": "system", "text": "Customer did not answer the call."})
        transcript_turns.append({"speaker": "agent", "text": reply})
        audit.append({"node": "calling_agent", "event": "no_answer", "visit_id": visit_id})
        return {
            "calling_result": res.model_dump(),
            "call_outcome": res.call_outcome,
            "route_next": "decision_agent",
            "final_message": reply,
            "transcript": transcript_turns,
            "audit_events": audit,
        }

    transcript_turns.append({"speaker": "customer_dtmf", "text": f"Pressed {clean_dtmf}"})

    # Key 1: Confirm
    if clean_dtmf == "1":
        reply = (
            "Thank you for confirming tomorrow's visit. Please share the appliance problem, "
            "a nearby address landmark, and your preferred time slot (in Hindi or English)."
        )
        res = CallingResult(
            answered=True,
            raw_dtmf_input="1",
            call_outcome="confirmed",
            reply_message=reply,
            should_collect_details=True,
        )
        route = "detail_agent"

    # Key 2: Cancel
    elif clean_dtmf == "2":
        reply = (
            "Your repair visit for tomorrow has been cancelled and the slot is released. "
            "No technician will be dispatched. Call us anytime to book again."
        )
        res = CallingResult(
            answered=True,
            raw_dtmf_input="2",
            call_outcome="cancelled",
            reply_message=reply,
            should_collect_details=False,
            free_slot=True,
        )
        route = "decision_agent"

    # Key 3: Reschedule
    elif clean_dtmf == "3":
        reply = (
            "No problem, let us reschedule. Please share the appliance problem, "
            "a nearby address landmark, and your preferred time slot (in Hindi or English)."
        )
        res = CallingResult(
            answered=True,
            raw_dtmf_input="3",
            call_outcome="reschedule",
            reply_message=reply,
            should_collect_details=True,
        )
        route = "detail_agent"

    # Wrong / invalid key (e.g., 7)
    else:
        shown = clean_dtmf if clean_dtmf else "<empty>"
        attempt = int(state.get("attempt_number") or 1)
        max_retries = int(state.get("max_dtmf_retries") or 2)
        if attempt < max_retries:
            reply = (
                f"Sorry, '{shown}' is not a valid option (attempt {attempt} of {max_retries} saved). "
                "Please press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule."
            )
        else:
            reply = (
                f"Sorry, '{shown}' is not a valid option. We have saved this attempt "
                f"({attempt} of {max_retries}) and flagged your visit for a callback so a "
                "technician is not dispatched blindly."
            )
        res = CallingResult(
            answered=True,
            raw_dtmf_input=clean_dtmf,
            call_outcome="wrong_key",
            reply_message=reply,
            should_collect_details=False,
            retry_required=True,
            free_slot=False,
        )
        route = "decision_agent"

    transcript_turns.append({"speaker": "agent", "text": reply})
    audit.append(
        {
            "node": "calling_agent",
            "event": res.call_outcome,
            "visit_id": visit_id,
            "raw_dtmf": clean_dtmf,
        }
    )

    return {
        "calling_result": res.model_dump(),
        "call_outcome": res.call_outcome,
        "route_next": route,
        "final_message": reply,
        "transcript": transcript_turns,
        "audit_events": audit,
    }
