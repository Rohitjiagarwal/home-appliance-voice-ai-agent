"""Task 3: Decision Agent — scheduling, slot capacity, waitlist fill, escalations, 1-line reasons."""

from __future__ import annotations

from typing import Any

from voice_agent.db.base import DuplicateSlotError, RelationalStore
from voice_agent.schemas import DecisionResult, VoiceAgentState


def _format_open_slots(open_slots: list[dict[str, str]]) -> str:
    """Format unique open slots with an available technician name for customer replies."""
    seen: dict[str, str] = {}
    for item in open_slots:
        slot = item["time_slot"]
        if slot not in seen:
            seen[slot] = item["technician_name"]
    if not seen:
        return "next business day"
    return ", ".join(f"{slot} ({tech})" for slot, tech in seen.items())


def _unique_slot_options(open_slots: list[dict[str, str]], limit: int = 4) -> list[dict[str, str]]:
    """Deduplicate open slot options by time_slot so UI shows one crisp button per timing."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in open_slots:
        if item["time_slot"] in seen:
            continue
        seen.add(item["time_slot"])
        out.append(item)
        if len(out) >= limit:
            break
    return out


class DecisionAgent:
    """Applies operational rules and database constraints to produce tomorrow's schedule."""

    def __init__(self, store: RelationalStore) -> None:
        self.store = store

    def __call__(self, state: VoiceAgentState) -> dict[str, Any]:
        visit_id = state["visit_id"]
        customer_id = state["customer_id"]
        service_date = state["service_date"]
        appliance_type = state["appliance_type"]
        scheduled_slot = state["scheduled_slot"]
        preferred_tech = state.get("assigned_technician_id")
        call_outcome = state.get("call_outcome", "")
        extracted = state.get("extracted_details") or {}
        rag = state.get("rag_result") or {}

        # ------------------------------------------------------------------
        # 1. Compliance / Do-Not-Call (highest legal priority)
        # ------------------------------------------------------------------
        if call_outcome == "dnd_opt_out" or extracted.get("do_not_call"):
            self.store.set_customer_dnd(customer_id)
            self.store.release_final_schedule_for_visit(visit_id)
            self.store.update_visit_status(
                visit_id,
                "dnd_opt_out",
                notes="Customer opted out (DND). Removed from automated calls; slot released.",
                release_technician=True,
            )
            reason = "Customer requested Do Not Call; marked DND in PostgreSQL, stopped outreach, and released slot for admin/waitlist."
            reply = (
                "We respect your request and have marked your number as Do Not Call. "
                "You will not receive further automated calls from us, and tomorrow's slot has been released."
            )
            decision = DecisionResult(
                decision_status="dnd_opt_out",
                slot_freed=True,
                human_handoff=True,
                handoff_priority="P4_COMPLIANCE",
                handoff_category="dnd_opt_out",
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, reply, "human_handoff")

        # ------------------------------------------------------------------
        # 2. Critical Safety Hazard (Case 6: burning smell, smoke, sparks)
        # ------------------------------------------------------------------
        if extracted.get("safety_hazard") or extracted.get("urgency") == "critical":
            self.store.update_visit_status(
                visit_id,
                "escalated_urgent",
                issue_summary=extracted.get("appliance_problem"),
                address_landmark=extracted.get("address_landmark"),
                notes="CRITICAL safety hazard reported. Hold from routine dispatch; P0 human escalation.",
                release_technician=False,
            )
            reason = (
                "Escalated immediately (P0): customer reported a burning smell/safety hazard; "
                "advised to unplug appliance and held for urgent human safety dispatch."
            )
            reply = (
                "SAFETY ALERT: Please turn off and unplug the appliance from the main switch immediately "
                "and do not use it. I am escalating this to our emergency team right now, and a specialist "
                "will call you urgently."
            )
            decision = DecisionResult(
                decision_status="escalated_urgent",
                assigned_technician_id=preferred_tech,
                assigned_slot=scheduled_slot,
                slot_freed=False,
                human_handoff=True,
                handoff_priority="P0_URGENT",
                handoff_category="safety_hazard",
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, reply, "human_handoff")

        # ------------------------------------------------------------------
        # 3. No Answer (Case 2)
        # ------------------------------------------------------------------
        if call_outcome == "no_answer":
            self.store.update_visit_status(
                visit_id,
                "no_answer_retry",
                notes="No answer on confirmation call. Do not dispatch blindly; SMS callback queued.",
            )
            reason = (
                f"Did not dispatch technician for {scheduled_slot}: customer did not answer; "
                "logged no_answer and queued SMS/human retry callback."
            )
            reply = state.get("final_message", "No answer recorded; queued SMS follow-up.")
            decision = DecisionResult(
                decision_status="no_answer_retry",
                slot_freed=False,
                human_handoff=True,
                handoff_priority="P3_CALLBACK",
                handoff_category="no_answer",
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, reply, "human_handoff")

        # ------------------------------------------------------------------
        # 4. Wrong DTMF Key (Case 1: presses 7)
        # ------------------------------------------------------------------
        if call_outcome == "wrong_key":
            raw_key = (state.get("calling_result") or {}).get("raw_dtmf_input")
            self.store.update_visit_status(
                visit_id,
                "wrong_key_retry",
                notes=f"Invalid DTMF key '{raw_key}'. Flagged for retry/callback.",
            )
            reason = (
                f"Saved wrong_key input '{raw_key}'; did not confirm slot blindly and "
                "flagged visit for retry/human callback."
            )
            reply = state.get("final_message", "Invalid key logged; flagged for callback.")
            decision = DecisionResult(
                decision_status="wrong_key_retry",
                slot_freed=False,
                human_handoff=True,
                handoff_priority="P3_CALLBACK",
                handoff_category="wrong_key",
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, reply, "human_handoff")

        # ------------------------------------------------------------------
        # 5. Direct Cancel (DTMF 2)
        # ------------------------------------------------------------------
        if call_outcome == "cancelled":
            self.store.release_final_schedule_for_visit(visit_id)
            self.store.update_visit_status(
                visit_id,
                "cancelled",
                notes="Customer pressed 2 to cancel; slot released for waiting list.",
                release_technician=True,
            )
            reason = (
                f"Customer pressed 2 to cancel; freed {preferred_tech} at {scheduled_slot} "
                "for the waiting list."
            )
            reply = state.get("final_message", "Visit cancelled and slot released.")
            decision = DecisionResult(
                decision_status="cancelled",
                slot_freed=True,
                human_handoff=False,
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, reply, "end")

        # ------------------------------------------------------------------
        # 6. Contradiction / Retraction (Case 3: pressed 1, then "not home")
        # ------------------------------------------------------------------
        if extracted.get("override_intent") == "cancel" or (
            extracted.get("customer_unavailable") and not extracted.get("preferred_slot")
        ):
            self.store.release_final_schedule_for_visit(visit_id)
            self.store.update_visit_status(
                visit_id,
                "cancelled_retracted",
                issue_summary=extracted.get("appliance_problem"),
                address_landmark=extracted.get("address_landmark"),
                notes="Customer pressed 1 initially, then stated they will not be home. Overrode confirmation and freed slot.",
                release_technician=True,
            )
            reason = (
                f"Overrode earlier DTMF 1 confirmation because customer said they will not be home; "
                f"freed {preferred_tech} at {scheduled_slot} for waitlist and flagged human rebook follow-up."
            )
            reply = (
                "Thanks for letting us know you will not be home tomorrow. I have cancelled tomorrow's "
                "confirmation so our technician does not visit an empty home, and our team can help you pick a new day."
            )
            decision = DecisionResult(
                decision_status="cancelled_retracted",
                slot_freed=True,
                human_handoff=True,
                handoff_priority="P2_CLARIFY",
                handoff_category="retracted_confirmation",
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, reply, "human_handoff")

        # ------------------------------------------------------------------
        # 7. Unanswered RAG Question (Case 7: unknown repair cost)
        # ------------------------------------------------------------------
        if rag and rag.get("escalate_to_human"):
            self.store.update_visit_status(
                visit_id,
                "human_handoff",
                issue_summary=extracted.get("appliance_problem"),
                address_landmark=extracted.get("address_landmark"),
                notes=f"RAG abstained on customer question: {rag.get('question')}",
            )
            q_text = rag.get("question", "customer question")
            is_price = any(k in q_text.lower() for k in ("cost", "price", "charge", "kitna", "kharcha"))
            reason = (
                f"Passed to human without guessing: RAG found no exact answer in FAQ/price list "
                f"for '{q_text}'."
            )
            reply = rag.get("answer", "I do not know that answer and am passing it to a human specialist.")
            decision = DecisionResult(
                decision_status="human_handoff",
                assigned_technician_id=preferred_tech,
                assigned_slot=scheduled_slot,
                slot_freed=False,
                human_handoff=True,
                handoff_priority="P3_BILLING" if is_price else "P2_CLARIFY",
                handoff_category="unknown_price" if is_price else "unknown_faq",
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, reply, "human_handoff")

        # ------------------------------------------------------------------
        # 8. Ambiguous / Vague Time Window (Case 4: "sometime after lunch, maybe")
        # ------------------------------------------------------------------
        target_slot = extracted.get("preferred_slot")
        if extracted.get("slot_ambiguous") or extracted.get("needs_clarification") or (
            call_outcome == "reschedule"
            and not target_slot
            and not (extracted.get("appliance_problem") or extracted.get("address_landmark") or (rag and rag.get("answered")))
        ):
            open_slots = self.store.list_open_slots(
                service_date, appliance_type, exclude_visit_id=visit_id
            )
            alt_options = _unique_slot_options(open_slots)
            raw_pref = extracted.get("time_preference_raw") or "unspecified window"
            self.store.update_visit_status(
                visit_id,
                "human_handoff",
                issue_summary=extracted.get("appliance_problem"),
                address_landmark=extracted.get("address_landmark"),
                notes=f"Ambiguous time preference: '{raw_pref}'. Needs human confirmation.",
            )
            alt_text = _format_open_slots(open_slots)
            reason = (
                f"Sent to human for slot clarification: time preference '{raw_pref}' is ambiguous; "
                "did not guess or auto-book a technician."
            )
            reply = (
                f"I noted your preferred window ('{raw_pref}'), which is slightly open-ended. "
                f"To avoid sending a technician at the wrong time, please pick an exact 2-hour slot "
                f"(currently open: {alt_text}) or our coordinator will confirm one with you."
            )
            decision = DecisionResult(
                decision_status="human_handoff",
                assigned_technician_id=preferred_tech,
                assigned_slot=scheduled_slot,
                slot_freed=False,
                human_handoff=True,
                handoff_priority="P2_CLARIFY",
                handoff_category="ambiguous_slot",
                alternative_slots=alt_options,
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, reply, "human_handoff")

        # ------------------------------------------------------------------
        # 8b. Check requested slot capacity early (Case 5: slot full)
        # ------------------------------------------------------------------
        if target_slot:
            slot_techs = self.store.find_available_technicians(
                service_date=service_date,
                time_slot=target_slot,
                appliance_type=appliance_type,
                exclude_visit_id=visit_id,
            )
            if not slot_techs:
                open_slots = self.store.list_open_slots(
                    service_date, appliance_type, exclude_visit_id=visit_id
                )
                alt_options = _unique_slot_options(open_slots)
                self.store.update_visit_status(
                    visit_id,
                    "human_handoff",
                    issue_summary=extracted.get("appliance_problem"),
                    address_landmark=extracted.get("address_landmark"),
                    notes=f"Requested slot {target_slot} is full for {appliance_type}. Offered alternatives.",
                )
                alt_str = _format_open_slots(open_slots)
                reason = (
                    f"Requested slot {target_slot} is already full for {appliance_type}; prevented double booking "
                    f"and escalated to human with alternatives ({alt_str})."
                )
                reply = (
                    f"Sorry, all matching technicians are already booked for {target_slot}. "
                    f"We cannot double-book that slot. Open slots tomorrow: {alt_str}. "
                    "Please select one of these open timings, or a coordinator will call to confirm."
                )
                decision = DecisionResult(
                    decision_status="human_handoff",
                    slot_freed=False,
                    human_handoff=True,
                    handoff_priority="P2_CLARIFY",
                    handoff_category="slot_full",
                    alternative_slots=alt_options,
                    decision_reason=reason,
                    customer_reply=reply,
                )
                return self._finish(decision, reply, "human_handoff")

        # ------------------------------------------------------------------
        # 8c. Multi-turn detail collection — do NOT auto-book missing details!
        # ------------------------------------------------------------------
        require_complete = state.get("require_complete_details", True)
        problem = (extracted.get("appliance_problem") or "").strip() or None
        landmark = (extracted.get("address_landmark") or "").strip() or None
        missing_fields: list[str] = []
        if not problem:
            missing_fields.append("appliance_problem")
        if not landmark:
            missing_fields.append("address_landmark")
        if not target_slot:
            missing_fields.append("preferred_slot")

        if require_complete and missing_fields:
            open_slots = self.store.list_open_slots(
                service_date, appliance_type, exclude_visit_id=visit_id
            )
            alt_options = _unique_slot_options(open_slots)
            alt_str = _format_open_slots(open_slots)

            rag_prefix = ""
            if rag and rag.get("answered"):
                rag_prefix = f"Regarding your question: {rag['answer']} "

            captured_parts: list[str] = []
            if problem:
                captured_parts.append(f"issue ('{problem}')")
            if landmark:
                captured_parts.append(f"landmark ('{landmark}')")
            if target_slot:
                captured_parts.append(f"time slot ({target_slot})")

            ask_parts: list[str] = []
            if "appliance_problem" in missing_fields:
                ask_parts.append(f"the {appliance_type} problem")
            if "address_landmark" in missing_fields:
                ask_parts.append("a nearby address landmark")
            if "preferred_slot" in missing_fields:
                ask_parts.append(
                    f"your preferred 2-hour time slot (open tomorrow: {alt_str}; "
                    f"your current scheduled slot is {scheduled_slot})"
                )

            if len(ask_parts) == 1:
                ask_text = ask_parts[0]
            elif len(ask_parts) == 2:
                ask_text = f"{ask_parts[0]} and {ask_parts[1]}"
            else:
                ask_text = ", ".join(ask_parts[:-1]) + f", and {ask_parts[-1]}"

            ack = f"Got it — I noted your {', '.join(captured_parts)}. " if captured_parts else ""
            reply = f"{rag_prefix}{ack}Before I confirm your booking, could you please share {ask_text}?"
            reason = (
                f"Did not book yet: waiting for customer to provide missing {', '.join(missing_fields)}."
            )
            # Save whatever partial info was captured without altering booking status.
            visit_now = self.store.get_visit(visit_id) or {}
            self.store.update_visit_status(
                visit_id,
                visit_now.get("status", "scheduled"),
                issue_summary=problem,
                address_landmark=landmark,
                notes=f"In progress: awaiting {', '.join(missing_fields)} from customer.",
            )
            decision = DecisionResult(
                decision_status="needs_details",
                assigned_technician_id=preferred_tech,
                assigned_slot=target_slot or scheduled_slot,
                slot_freed=False,
                human_handoff=False,
                missing_fields=missing_fields,
                alternative_slots=alt_options,
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, reply, "end")

        # ------------------------------------------------------------------
        # 9. Slot Availability Check + Atomic Booking (handles Case 5: slot full)
        # ------------------------------------------------------------------
        desired_slot = target_slot or scheduled_slot
        available_techs = self.store.find_available_technicians(
            service_date=service_date,
            time_slot=desired_slot,
            appliance_type=appliance_type,
            exclude_visit_id=visit_id,
        )

        if not available_techs:
            open_slots = self.store.list_open_slots(
                service_date, appliance_type, exclude_visit_id=visit_id
            )
            alt_options = _unique_slot_options(open_slots)
            self.store.update_visit_status(
                visit_id,
                "human_handoff",
                issue_summary=problem,
                address_landmark=landmark,
                notes=f"Requested slot {desired_slot} is full for {appliance_type}. Offered alternatives.",
            )
            alt_str = _format_open_slots(open_slots)
            reason = (
                f"Requested slot {desired_slot} is already full for {appliance_type}; prevented double booking "
                f"and escalated to human with alternatives ({alt_str})."
            )
            reply = (
                f"Sorry, all matching technicians are already booked for {desired_slot}. "
                f"We cannot double-book that slot. Open slots tomorrow: {alt_str}. "
                "Please select one of these open timings, or a coordinator will call to confirm."
            )
            decision = DecisionResult(
                decision_status="human_handoff",
                slot_freed=False,
                human_handoff=True,
                handoff_priority="P2_CLARIFY",
                handoff_category="slot_full",
                alternative_slots=alt_options,
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, decision.customer_reply, "human_handoff")

        # Prefer original technician if free and skilled in desired_slot.
        chosen = next(
            (t for t in available_techs if t["technician_id"] == preferred_tech),
            available_techs[0],
        )

        rag_note = ""
        rag_answer = ""
        if rag and rag.get("answered"):
            rag_note = " FAQ question answered via RAG."
            rag_answer = f" Regarding your question: {rag['answer']}"

        moved = desired_slot != scheduled_slot or chosen["technician_id"] != preferred_tech
        action_verb = "Rescheduled & confirmed" if moved else "Confirmed"
        reason = (
            f"{action_verb} with {chosen['name']} ({chosen['technician_id']}) at {desired_slot}; "
            f"appliance problem, landmark ('{landmark or 'provided'}'), and slot are clear and skill matches {appliance_type}.{rag_note}"
        )

        try:
            self.store.book_final_schedule(
                {
                    "service_date": service_date,
                    "technician_id": chosen["technician_id"],
                    "time_slot": desired_slot,
                    "visit_id": visit_id,
                    "waitlist_id": None,
                    "customer_id": customer_id,
                    "appliance_type": appliance_type,
                    "entry_type": "confirmed",
                    "decision_reason": reason,
                }
            )
        except DuplicateSlotError:
            open_slots = self.store.list_open_slots(
                service_date, appliance_type, exclude_visit_id=visit_id
            )
            alt_options = _unique_slot_options(open_slots)
            alt_str = _format_open_slots(open_slots)
            reason = (
                f"Database prevented double booking for {chosen['technician_id']} at {desired_slot}; "
                f"escalated to human with open alternatives ({alt_str})."
            )
            reply = (
                f"Sorry, {desired_slot} was just taken. Open slots tomorrow: {alt_str}. "
                "Please choose one of these open timings, or our coordinator will call to confirm."
            )
            decision = DecisionResult(
                decision_status="human_handoff",
                human_handoff=True,
                handoff_priority="P2_CLARIFY",
                handoff_category="slot_conflict_race",
                alternative_slots=alt_options,
                decision_reason=reason,
                customer_reply=reply,
            )
            return self._finish(decision, decision.customer_reply, "human_handoff")

        self.store.update_visit_status(
            visit_id,
            "confirmed",
            scheduled_slot=desired_slot,
            assigned_technician_id=chosen["technician_id"],
            issue_summary=problem,
            address_landmark=landmark,
            notes=f"{action_verb} for {chosen['technician_id']} at {desired_slot}.",
        )
        reply = (
            f"Your {appliance_type} visit is {'rescheduled and confirmed' if moved else 'confirmed'} "
            f"for tomorrow {desired_slot} with technician {chosen['name']}"
            f"{f' (landmark: {landmark})' if landmark else ''}.{rag_answer}"
        )
        decision = DecisionResult(
            decision_status="confirmed",
            assigned_technician_id=chosen["technician_id"],
            assigned_technician_name=chosen["name"],
            assigned_slot=desired_slot,
            slot_freed=False,
            human_handoff=False,
            decision_reason=reason,
            customer_reply=reply,
        )
        return self._finish(decision, reply, "end")

    @staticmethod
    def _finish(decision: DecisionResult, reply: str, route: str) -> dict[str, Any]:
        return {
            "decision_result": decision.model_dump(),
            "human_handoff": decision.human_handoff,
            "final_message": reply,
            "route_next": route,
            "transcript": [{"speaker": "agent", "text": reply}],
            "audit_events": [
                {
                    "node": "decision_agent",
                    "event": decision.decision_status,
                    "human_handoff": decision.human_handoff,
                    "reason": decision.decision_reason,
                }
            ],
        }


def fill_waitlist_slots(store: RelationalStore, service_date: str) -> list[dict[str, Any]]:
    """Assign freed technician slots to waiting-list customers ordered by priority."""
    waitlist = store.list_waiting_list(service_date, status="waiting")
    outcomes: list[dict[str, Any]] = []

    for entry in waitlist:
        if entry.get("do_not_call"):
            reason = f"Skipped {entry['waitlist_id']}: customer is flagged Do Not Call."
            store.update_waitlist_reason(entry["waitlist_id"], reason)
            outcomes.append({"waitlist_id": entry["waitlist_id"], "status": "skipped_dnd", "reason": reason})
            continue

        candidate_slots = [entry["preferred_slot"], *entry.get("flexible_slots", [])]
        placed = False

        for slot in candidate_slots:
            techs = store.find_available_technicians(service_date, slot, entry["appliance_type"])
            if not techs:
                continue
            chosen = techs[0]
            pref_note = "preferred slot" if slot == entry["preferred_slot"] else "flexible backup slot"
            reason = (
                f"Promoted from waiting list (priority {entry['priority']}) into freed {pref_note} "
                f"{slot} with {chosen['name']} ({chosen['technician_id']}), matching {entry['appliance_type']} skill."
            )
            try:
                store.book_final_schedule(
                    {
                        "service_date": service_date,
                        "technician_id": chosen["technician_id"],
                        "time_slot": slot,
                        "visit_id": None,
                        "waitlist_id": entry["waitlist_id"],
                        "customer_id": entry["customer_id"],
                        "appliance_type": entry["appliance_type"],
                        "entry_type": "waitlist_promoted",
                        "decision_reason": reason,
                    }
                )
            except DuplicateSlotError:
                continue

            store.promote_waitlist_entry(entry["waitlist_id"], chosen["technician_id"], slot, reason)
            outcomes.append(
                {
                    "waitlist_id": entry["waitlist_id"],
                    "customer_name": entry["customer_name"],
                    "appliance_type": entry["appliance_type"],
                    "status": "promoted",
                    "assigned_technician_id": chosen["technician_id"],
                    "assigned_technician_name": chosen["name"],
                    "assigned_slot": slot,
                    "reason": reason,
                }
            )
            placed = True
            break

        if not placed:
            tried = ", ".join(candidate_slots)
            reason = (
                f"Kept on waiting list: no free technician with {entry['appliance_type']} skill "
                f"available in requested slot(s) ({tried})."
            )
            store.update_waitlist_reason(entry["waitlist_id"], reason)
            outcomes.append(
                {
                    "waitlist_id": entry["waitlist_id"],
                    "customer_name": entry["customer_name"],
                    "appliance_type": entry["appliance_type"],
                    "status": "waiting",
                    "assigned_technician_id": None,
                    "assigned_technician_name": None,
                    "assigned_slot": None,
                    "reason": reason,
                }
            )

    return outcomes
