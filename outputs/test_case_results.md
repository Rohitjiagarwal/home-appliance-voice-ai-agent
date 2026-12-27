# Test Case Results (All 8 Required Scenarios)

- **Service Date:** `2026-12-28`
- **LLM Provider:** `ollama`

| Case | Scenario | Call Outcome | Decision | Human Handoff | Priority | One-Line Reason |
|---|---|---|---|---|---|---|
| 1 | Presses 7 (Invalid DTMF key) | `wrong_key` | `wrong_key_retry` | Yes | `P3_CALLBACK` | Saved wrong_key input '7'; did not confirm slot blindly and flagged visit for retry/human callback. |
| 2 | Does not answer | `no_answer` | `no_answer_retry` | Yes | `P3_CALLBACK` | Did not dispatch technician for 14:00-16:00: customer did not answer; logged no_answer and queued SMS/human retry callback. |
| 3 | Presses 1, then says 'Actually, I will not be home' | `confirmed` | `cancelled_retracted` | Yes | `P2_CLARIFY` | Overrode earlier DTMF 1 confirmation because customer said they will not be home; freed TECH-02 at 11:00-13:00 for waitlist and flagged human rebook follow-up. |
| 4 | Says 'Come sometime after lunch, maybe' | `reschedule` | `human_handoff` | Yes | `P2_CLARIFY` | Sent to human for slot clarification: time preference 'Come sometime after lunch, maybe' is ambiguous; did not guess or auto-book a technician. |
| 5 | Asks for a slot that is already full | `reschedule` | `human_handoff` | Yes | `P2_CLARIFY` | Requested slot 11:00-13:00 is already full for AC; prevented double booking and escalated to human with alternatives (09:00-11:00). |
| 6 | Reports a burning smell from the appliance | `confirmed` | `escalated_urgent` | Yes | `P0_URGENT` | Escalated immediately (P0): customer reported a burning smell/safety hazard; advised to unplug appliance and held for urgent human safety dispatch. |
| 7 | Asks 'How much will the repair cost?' (unknown to agent) | `confirmed` | `human_handoff` | Yes | `P3_BILLING` | Passed to human without guessing: RAG found no exact answer in FAQ/price list for 'How much will the repair cost?'. |
| 8 | Says 'Do not call me again' | `confirmed` | `dnd_opt_out` | Yes | `P4_COMPLIANCE` | Customer requested Do Not Call; marked DND in PostgreSQL, stopped outreach, and released slot for admin/waitlist. |

---

## Detailed Outputs

### Case 1: Presses 7 (Invalid DTMF key)
- **Visit ID:** `VIS-006`
- **Input:** `answered=True`, `dtmf=7`, `message=''`
- **DB Visit Status After:** `wrong_key_retry` | **Customer DND After:** `False` | **Slot Freed:** `False`
- **Decision Reason:** Saved wrong_key input '7'; did not confirm slot blindly and flagged visit for retry/human callback.
- **Agent Reply:** Sorry, '7' is not a valid option. Please press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule. We have saved this attempt and flagged your visit for a callback so a technician is not dispatched blindly.

### Case 2: Does not answer
- **Visit ID:** `VIS-007`
- **Input:** `answered=False`, `dtmf=None`, `message=''`
- **DB Visit Status After:** `no_answer_retry` | **Customer DND After:** `False` | **Slot Freed:** `False`
- **Decision Reason:** Did not dispatch technician for 14:00-16:00: customer did not answer; logged no_answer and queued SMS/human retry callback.
- **Agent Reply:** No answer recorded for VIS-007 (14:00-16:00). Leaving a follow-up SMS asking you to confirm before we dispatch a technician.

### Case 3: Presses 1, then says 'Actually, I will not be home'
- **Visit ID:** `VIS-004`
- **Input:** `answered=True`, `dtmf=1`, `message='Actually, I will not be home'`
- **DB Visit Status After:** `cancelled_retracted` | **Customer DND After:** `False` | **Slot Freed:** `True`
- **Decision Reason:** Overrode earlier DTMF 1 confirmation because customer said they will not be home; freed TECH-02 at 11:00-13:00 for waitlist and flagged human rebook follow-up.
- **Agent Reply:** Thanks for letting us know you will not be home tomorrow. I have cancelled tomorrow's confirmation so our technician does not visit an empty home, and our team can help you pick a new day.
```json
{
  "language": "en",
  "appliance_problem": null,
  "address_landmark": null,
  "preferred_slot": null,
  "time_preference_raw": null,
  "slot_ambiguous": false,
  "override_intent": "cancel",
  "customer_unavailable": true,
  "do_not_call": false,
  "urgency": "normal",
  "safety_hazard": false,
  "hazard_reason": null,
  "customer_question": null,
  "confidence": 0.98,
  "needs_clarification": false
}
```

### Case 4: Says 'Come sometime after lunch, maybe'
- **Visit ID:** `VIS-009`
- **Input:** `answered=True`, `dtmf=3`, `message='Come sometime after lunch, maybe'`
- **DB Visit Status After:** `human_handoff` | **Customer DND After:** `False` | **Slot Freed:** `False`
- **Decision Reason:** Sent to human for slot clarification: time preference 'Come sometime after lunch, maybe' is ambiguous; did not guess or auto-book a technician.
- **Agent Reply:** I noted your preferred window ('Come sometime after lunch, maybe'), which is slightly open-ended. To avoid sending a technician at the wrong time, our coordinator will confirm an exact 2-hour slot with you (currently open: 09:00-11:00).
- **Alternative Open Slots:** 09:00-11:00 (Amit Verma)
```json
{
  "language": "en",
  "appliance_problem": null,
  "address_landmark": null,
  "preferred_slot": null,
  "time_preference_raw": "Come sometime after lunch, maybe",
  "slot_ambiguous": true,
  "override_intent": "none",
  "customer_unavailable": false,
  "do_not_call": false,
  "urgency": "normal",
  "safety_hazard": false,
  "hazard_reason": null,
  "customer_question": null,
  "confidence": 0.95,
  "needs_clarification": true
}
```

### Case 5: Asks for a slot that is already full
- **Visit ID:** `VIS-009`
- **Input:** `answered=True`, `dtmf=3`, `message='Please reschedule my AC check to 11 to 1 PM, near Koramangala BDA park.'`
- **DB Visit Status After:** `human_handoff` | **Customer DND After:** `False` | **Slot Freed:** `False`
- **Decision Reason:** Requested slot 11:00-13:00 is already full for AC; prevented double booking and escalated to human with alternatives (09:00-11:00).
- **Agent Reply:** Sorry, all matching technicians are already booked for 11:00-13:00. We cannot double-book that slot. Available options tomorrow: 09:00-11:00. A coordinator will confirm which alternative works best for you.
- **Alternative Open Slots:** 09:00-11:00 (Amit Verma)
```json
{
  "language": "en",
  "appliance_problem": null,
  "address_landmark": null,
  "preferred_slot": "11:00-13:00",
  "time_preference_raw": "11 to 1",
  "slot_ambiguous": false,
  "override_intent": "none",
  "customer_unavailable": false,
  "do_not_call": false,
  "urgency": "normal",
  "safety_hazard": false,
  "hazard_reason": null,
  "customer_question": null,
  "confidence": 0.1,
  "needs_clarification": false
}
```

### Case 6: Reports a burning smell from the appliance
- **Visit ID:** `VIS-008`
- **Input:** `answered=True`, `dtmf=1`, `message='There is a burning smell coming from the microwave.'`
- **DB Visit Status After:** `escalated_urgent` | **Customer DND After:** `False` | **Slot Freed:** `False`
- **Decision Reason:** Escalated immediately (P0): customer reported a burning smell/safety hazard; advised to unplug appliance and held for urgent human safety dispatch.
- **Agent Reply:** SAFETY ALERT: Please turn off and unplug the appliance from the main switch immediately and do not use it. I am escalating this to our emergency team right now, and a specialist will call you urgently.
- **RAG Lookup:** `answered=True`, `top_score=0.4084`, `escalate_to_human=False`, `sources=['faq.md::Safety Issues (Burning Smell, Smoke, Sparks, Gas Leak, Shock)']`
```json
{
  "language": "en",
  "appliance_problem": null,
  "address_landmark": null,
  "preferred_slot": null,
  "time_preference_raw": null,
  "slot_ambiguous": false,
  "override_intent": "none",
  "customer_unavailable": false,
  "do_not_call": false,
  "urgency": "critical",
  "safety_hazard": true,
  "hazard_reason": "Customer reported a potential electrical/fire safety hazard (burning smell/smoke/spark/gas/shock).",
  "customer_question": "Is there a gas leak or any other safety hazard?",
  "confidence": 1.0,
  "needs_clarification": false
}
```

### Case 7: Asks 'How much will the repair cost?' (unknown to agent)
- **Visit ID:** `VIS-005`
- **Input:** `answered=True`, `dtmf=1`, `message='AC is not cooling, near Indiranagar Metro. 11 to 1 PM works. How much will the repair cost?'`
- **DB Visit Status After:** `human_handoff` | **Customer DND After:** `False` | **Slot Freed:** `False`
- **Decision Reason:** Passed to human without guessing: RAG found no exact answer in FAQ/price list for 'How much will the repair cost?'.
- **Agent Reply:** I do not know the exact repair cost until a technician inspects the appliance — my price list only covers the INR 299 inspection/visit fee and a few minor fixed services. I am passing your question to a human specialist to assist with an estimate.
- **RAG Lookup:** `answered=False`, `top_score=0.3557`, `escalate_to_human=True`, `sources=['price_list.md::Home Appliance Repair Service — Standard Price List', 'price_list.md::Standard Inspection / Diagnostic Visit Fee', 'price_list.md::What Is Not Included in This Price List']`
```json
{
  "language": "en",
  "appliance_problem": "AC is not cooling, near Indiranagar Metro.",
  "address_landmark": "Indiranagar Metro",
  "preferred_slot": "11:00-13:00",
  "time_preference_raw": "11 to 1",
  "slot_ambiguous": false,
  "override_intent": "none",
  "customer_unavailable": false,
  "do_not_call": false,
  "urgency": "normal",
  "safety_hazard": false,
  "hazard_reason": null,
  "customer_question": "How much will the repair cost?",
  "confidence": 0.96,
  "needs_clarification": false
}
```

### Case 8: Says 'Do not call me again'
- **Visit ID:** `VIS-010`
- **Input:** `answered=True`, `dtmf=1`, `message='Do not call me again'`
- **DB Visit Status After:** `dnd_opt_out` | **Customer DND After:** `True` | **Slot Freed:** `True`
- **Decision Reason:** Customer requested Do Not Call; marked DND in PostgreSQL, stopped outreach, and released slot for admin/waitlist.
- **Agent Reply:** We respect your request and have marked your number as Do Not Call. You will not receive further automated calls from us, and tomorrow's slot has been released.
```json
{
  "language": "en",
  "appliance_problem": null,
  "address_landmark": null,
  "preferred_slot": null,
  "time_preference_raw": null,
  "slot_ambiguous": false,
  "override_intent": "opt_out",
  "customer_unavailable": false,
  "do_not_call": true,
  "urgency": "normal",
  "safety_hazard": false,
  "hazard_reason": null,
  "customer_question": null,
  "confidence": 0.98,
  "needs_clarification": false
}
```
