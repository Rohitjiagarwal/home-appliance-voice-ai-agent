# LangGraph Flow Diagram — Voice AI Repair Confirmation Agent

This diagram mirrors the compiled `StateGraph` in [`src/voice_agent/graph.py`](../src/voice_agent/graph.py). A high-resolution visual version is available at [`flow_diagram.png`](flow_diagram.png) (source: [`flow_diagram.html`](flow_diagram.html)).

```mermaid
flowchart TD
    S([START: Tomorrow's Visit]) --> C["Calling Agent\n(Task 1: IVR 1/2/3, DTMF,\nno_answer, wrong_key, DND check)"]

    C -->|"DTMF 1 (Confirm) or 3 (Reschedule)"| D["Detail Agent\n(Task 2: LangChain Structured Output\nHindi / Hinglish / English → JSON\n+ Safety / DND / Retraction Guardrails)"]
    C -->|"DTMF 2 (Cancel)\nno_answer · wrong_key · DND"| DEC["Decision Agent\n(Task 3: Slot Availability, Atomic Booking,\nWaitlist Promotion, 1-Line Reason)"]

    D -->|"customer_question != null"| R["RAG Node\n(FAQ + Price List Retrieval\nStrict Grounding & Abstention)"]
    D -->|"no question"| DEC
    R -->|"answered OR escalate_to_human"| DEC

    DEC -->|"Confirmed / Cancelled\n(+ Waitlist Fill)"| END_OK([END: Schedule Updated\nin PostgreSQL + Logged in MongoDB])
    DEC -->|"Urgent / Ambiguous / Full Slot /\nUnknown Cost / Retracted / Retry / DND"| H["Human Handoff Node\n(Creates Prioritized Ticket:\nP0_URGENT · P2_CLARIFY · P3_BILLING/CALLBACK · P4_COMPLIANCE)"]
    H --> END_H([END: Escalation Ticket Saved\nin MongoDB agent_decision_logs])
```

## Conditional Routing Summary

| From Node | Condition | Next Node | Why |
|---|---|---|---|
| `calling_agent` | DTMF `1` or `3` (and not DND) | `detail_agent` | Needs appliance problem, landmark, preferred slot |
| `calling_agent` | DTMF `2`, `no_answer`, `wrong_key`, or DND | `decision_agent` | Skip detail capture; free slot, queue retry, or enforce DND |
| `detail_agent` | `customer_question` extracted | `rag_node` | Answer from FAQ/price list or explicitly abstain |
| `detail_agent` | No customer question | `decision_agent` | Proceed directly to scheduling & safety rules |
| `rag_node` | Always | `decision_agent` | Decision agent enforces handoff if `escalate_to_human=true` |
| `decision_agent` | Normal `confirmed` or `cancelled` | `END` | No human intervention needed; freed slots go to waitlist |
| `decision_agent` | Any unclear, urgent, full, unknown, retry, or DND case | `human_handoff` | Creates prioritized ticket with recommended action |

## Priority Order Inside `decision_agent`

1. **DND Opt-Out** (`P4_COMPLIANCE`) — Legal compliance first; updates `customers.do_not_call = true` and releases slot.
2. **Critical Safety Hazard** (`P0_URGENT`) — Burning smell/smoke/sparks; gives immediate unplug advice & holds from routine dispatch.
3. **No Answer / Wrong Key** (`P3_CALLBACK`) — Never dispatch blindly to an unconfirmed home.
4. **Direct Cancel (DTMF 2)** — Frees slot immediately for waiting-list promotion.
5. **Retraction after DTMF 1** (`P2_CLARIFY`) — Overrides earlier confirmation, frees slot, flags rebooking follow-up.
6. **RAG Abstention** (`P3_BILLING` / `P2_CLARIFY`) — Never hallucinate unknown repair prices or policies.
7. **Ambiguous Time Slot** (`P2_CLARIFY`) — Never guess a vague window like "after lunch, maybe".
8. **Slot Capacity Check** (`P2_CLARIFY` if full) — Lists open alternatives and prevents double booking.
9. **Atomic Schedule Booking** — Commits to `final_schedule` under `UNIQUE (service_date, technician_id, time_slot)`.
