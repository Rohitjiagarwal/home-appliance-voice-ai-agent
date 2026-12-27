# Tomorrow's Simulation Report (2026-12-28)

- **DB Backend:** `postgres_mongo`
- **LLM Provider:** `ollama`
- **Run ID:** `batch-7df6241c`

## 1. Call Outcomes (10 Booked Visits)

| Visit | Customer | Appliance | Initial Slot | DTMF | Decision | Tech / Slot | Human? | One-Line Reason |
|---|---|---|---|---|---|---|---|---|
| VIS-001 | Priya Sharma | AC | 09:00-11:00 | `1` | `confirmed` | TECH-01 / 09:00-11:00 | No | Confirmed with Rajesh Kumar (TECH-01) at 09:00-11:00; appliance problem, landmark, and slot are clear and skill matches AC. FAQ question answered via RAG. |
| VIS-002 | Rohan Mehta | Water Purifier | 09:00-11:00 | `1` | `confirmed` | TECH-02 / 09:00-11:00 | No | Confirmed with Suresh Nair (TECH-02) at 09:00-11:00; appliance problem, landmark, and slot are clear and skill matches Water Purifier. |
| VIS-003 | Anita Desai | Washing Machine | 11:00-13:00 | `2` | `cancelled` | — | No | Customer pressed 2 to cancel; freed TECH-01 at 11:00-13:00 for the waiting list. |
| VIS-004 | Vikram Singh | Microwave | 11:00-13:00 | `1` | `cancelled_retracted` | — | Yes (P2_CLARIFY) | Overrode earlier DTMF 1 confirmation because customer said they will not be home; freed TECH-02 at 11:00-13:00 for waitlist and flagged human rebook follow-up. |
| VIS-005 | Deepa Joshi | AC | 11:00-13:00 | `1` | `confirmed` | TECH-03 / 11:00-13:00 | No | Confirmed with Amit Verma (TECH-03) at 11:00-13:00; appliance problem, landmark, and slot are clear and skill matches AC. |
| VIS-006 | Arjun Rao | Refrigerator | 14:00-16:00 | `7` | `wrong_key_retry` | — | Yes (P3_CALLBACK) | Saved wrong_key input '7'; did not confirm slot blindly and flagged visit for retry/human callback. |
| VIS-007 | Meera Kulkarni | Washing Machine | 14:00-16:00 | `no_answer` | `no_answer_retry` | — | Yes (P3_CALLBACK) | Did not dispatch technician for 14:00-16:00: customer did not answer; logged no_answer and queued SMS/human retry callback. |
| VIS-008 | Sanjay Gupta | Microwave | 14:00-16:00 | `1` | `escalated_urgent` | TECH-03 / 14:00-16:00 | Yes (P0_URGENT) | Escalated immediately (P0): customer reported a burning smell/safety hazard; advised to unplug appliance and held for urgent human safety dispatch. |
| VIS-009 | Neha Kapoor | AC | 16:00-18:00 | `3` | `human_handoff` | TECH-01 / 16:00-18:00 | Yes (P2_CLARIFY) | Sent to human for slot clarification: time preference 'Come sometime after lunch, maybe' is ambiguous; did not guess or auto-book a technician. |
| VIS-010 | Manoj Tiwari | Refrigerator | 16:00-18:00 | `1` | `dnd_opt_out` | — | Yes (P4_COMPLIANCE) | Customer requested Do Not Call; marked DND in PostgreSQL, stopped outreach, and released slot for admin/waitlist. |

## 2. Waiting List Outcomes (4 Customers)

| Waitlist | Customer | Appliance | Status | Assigned Tech / Slot | One-Line Reason |
|---|---|---|---|---|---|
| WL-01 | Kavita Iyer | Washing Machine | `promoted` | TECH-01 / 11:00-13:00 | Promoted from waiting list (priority 1) into freed preferred slot 11:00-13:00 with Rajesh Kumar (TECH-01), matching Washing Machine skill. |
| WL-02 | Siddharth Bose | Microwave | `promoted` | TECH-02 / 11:00-13:00 | Promoted from waiting list (priority 2) into freed preferred slot 11:00-13:00 with Suresh Nair (TECH-02), matching Microwave skill. |
| WL-03 | Pooja Verma | AC | `promoted` | TECH-03 / 16:00-18:00 | Promoted from waiting list (priority 3) into freed preferred slot 16:00-18:00 with Amit Verma (TECH-03), matching AC skill. |
| WL-04 | Imran Shaikh | Water Purifier | `waiting` | — | Kept on waiting list: no free technician with Water Purifier skill available in requested slot(s) (09:00-11:00). |

## 3. Final Schedule by Technician (Zero Double Bookings)

| Technician | Zone | Slot | Type | Ref | Customer | Appliance | Reason |
|---|---|---|---|---|---|---|---|
| TECH-01 (Rajesh Kumar) | South Bengaluru | `09:00-11:00` | `confirmed` | VIS-001 | Priya Sharma | AC | Confirmed with Rajesh Kumar (TECH-01) at 09:00-11:00; appliance problem, landmark, and slot are clear and skill matches AC. FAQ question answered via RAG. |
| TECH-01 (Rajesh Kumar) | South Bengaluru | `11:00-13:00` | `waitlist_promoted` | WL-01 | Kavita Iyer | Washing Machine | Promoted from waiting list (priority 1) into freed preferred slot 11:00-13:00 with Rajesh Kumar (TECH-01), matching Washing Machine skill. |
| TECH-02 (Suresh Nair) | East Bengaluru | `09:00-11:00` | `confirmed` | VIS-002 | Rohan Mehta | Water Purifier | Confirmed with Suresh Nair (TECH-02) at 09:00-11:00; appliance problem, landmark, and slot are clear and skill matches Water Purifier. |
| TECH-02 (Suresh Nair) | East Bengaluru | `11:00-13:00` | `waitlist_promoted` | WL-02 | Siddharth Bose | Microwave | Promoted from waiting list (priority 2) into freed preferred slot 11:00-13:00 with Suresh Nair (TECH-02), matching Microwave skill. |
| TECH-03 (Amit Verma) | Central Bengaluru | `11:00-13:00` | `confirmed` | VIS-005 | Deepa Joshi | AC | Confirmed with Amit Verma (TECH-03) at 11:00-13:00; appliance problem, landmark, and slot are clear and skill matches AC. |
| TECH-03 (Amit Verma) | Central Bengaluru | `16:00-18:00` | `waitlist_promoted` | WL-03 | Pooja Verma | AC | Promoted from waiting list (priority 3) into freed preferred slot 16:00-18:00 with Amit Verma (TECH-03), matching AC skill. |
