# One-Page Integration Design (No Code)

> Visual single-page sheet: [`integration_design.png`](integration_design.png) | Printable PDF: [`integration_design.pdf`](integration_design.pdf)

This page shows how the **Voice AI Agent Service** plugs into an existing **Home Appliance Repair Booking Platform** without replacing the core platform.

```mermaid
flowchart LR
    BP["Existing Booking Platform\n(CRM + Dispatch UI)"] -->|"POST /v1/confirmations/batch"| VA["Voice AI Agent Service\n(FastAPI + LangGraph)"]
    VA -->|"Dial API (Twilio / Exotel)"| TEL["Telephony Provider\n(SIP / PSTN / STT / TTS)"]
    TEL -->|"Signed Webhooks\n(status, DTMF, transcript)"| VA
    VA -->|"Idempotent Callback\nPOST /hooks/visit-decision"| BP
    VA <--> PG[("PostgreSQL\nCustomers, Visits, Techs,\nWaitlist, Calls, Schedule")]
    VA <--> MG[("MongoDB\nTranscripts, Extracted JSON,\nDecision Logs")]
    VA <--> Q["Redis / Job Queue\n(Retries + DLQ)"]
    VA -->|"P0–P4 Tickets"| HD["Human Escalation Desk\n(Slack / Zendesk / CRM)"]
    VA -.->|"Async Traces"| LS["LangSmith\nObservability"]
```

## 1. REST APIs

| Direction | Endpoint | Purpose | Auth / Key Controls |
|---|---|---|---|
| Booking Platform → Voice AI | `POST /v1/confirmations/batch` | Trigger confirmation calls for tomorrow's booked visits (`service_date`) | mTLS / Bearer API key, `Idempotency-Key` |
| Booking Platform → Voice AI | `GET /v1/schedules/{service_date}` | Read final confirmed & waitlisted schedule grouped by technician | RBAC service token |
| Booking Platform → Voice AI | `POST /v1/customers/{id}/dnd` | Sync opt-out changes from CRM/app directly into voice guardrails | Signed internal service token |
| Voice AI → Human Desk | `POST /v1/escalations` | Create prioritized ticket (`P0_URGENT`..`P4_COMPLIANCE`) with summary & alternatives | Webhook secret + SLA routing |
| Voice AI → Booking Platform | `POST /hooks/visit-decision` | Push final status (`confirmed`, `cancelled`, `waitlist_promoted`, `human_handoff`) + 1-line reason | HMAC-SHA256 + retry queue |

## 2. Webhooks (Telephony & Events)

| Webhook | Source | Payload Highlights | Security & Idempotency |
|---|---|---|---|
| `POST /webhooks/telephony/call-status` | Twilio / Exotel | `call_sid`, `status` (`ringing`/`answered`/`no-answer`/`failed`), `attempt` | Verify `X-Twilio-Signature` / provider HMAC |
| `POST /webhooks/telephony/dtmf` | Twilio / Exotel | `call_sid`, `digits` (`1`/`2`/`3`/`7`), `visit_id` | Deduplicate by `(call_sid, event_id)` |
| `POST /webhooks/telephony/transcript` | STT / Provider | `call_sid`, `language` (`en`/`hi`), `utterance_text`, `recording_url` | PII redaction, async enqueue (< 2s ACK) |
| `POST /webhooks/human/resolution` | Escalation Desk | `ticket_id`, `resolution`, `confirmed_slot`, `technician_id` | Re-checks Postgres `UNIQUE` slot lock |

## 3. Database Tables & Ownership

- **PostgreSQL (System of Record — ACID, FKs, Hard Uniqueness)**
  - `customers` (`customer_id`, `phone`, `language`, **`do_not_call`**)
  - `technicians` (`technician_id`, `name`, `zone`, `skills[]`, `active`)
  - `visits` (`visit_id`, `service_date`, `customer_id`, `scheduled_slot`, `assigned_technician_id`, `status`) + partial unique index on active holds
  - `waiting_list` (`waitlist_id`, `priority`, `appliance_type`, `preferred_slot`, `flexible_slots[]`, `status`)
  - `call_responses` (`call_id` UNIQUE, `visit_id`, `answered`, `raw_dtmf_input`, `call_outcome`, `mongo_log_ref`)
  - `final_schedule` — **`UNIQUE (service_date, technician_id, time_slot)`** prevents double booking even under concurrent workers
- **MongoDB (Flexible, Append-Heavy AI Logs)**
  - `call_transcripts` (variable multilingual turns), `extracted_json` (evolving LLM schema + confidence), `agent_decision_logs` (`human_handoff`, `handoff_priority`, `decision_reason`, `audit_events`)

## 4. Failure Handling & Reliability

| Failure Mode | Mitigation |
|---|---|
| **Telephony timeout / call drop / no answer** | Save `no_answer` immediately; enqueue retry job with backoff (15 min → 1 hr, max 2 retries) + SMS/WhatsApp link; never dispatch blindly. |
| **LLM timeout / 429 / malformed JSON** | 2 retries with exponential backoff + jitter → automatic fallback model (OpenAI → Gemini / Ollama) → deterministic safety/DND rules → if still failing, create `human_handoff` ticket. |
| **Duplicate webhook / worker race** | Idempotency key on `call_id`; `SELECT ... FOR UPDATE` + PostgreSQL `UNIQUE (service_date, technician_id, time_slot)` blocks double booking (`SQLSTATE 23505`). |
| **Booking Platform callback down (5xx)** | Outbox table + queue retry (backoff up to 6 hrs) → Dead-Letter Queue (DLQ) + PagerDuty/Slack alert; schedule remains intact locally. |
| **MongoDB slow or unavailable** | Postgres call response & schedule remain atomic; buffer log write in queue and replay asynchronously without losing confirmed bookings. |
| **Safety / Compliance failure** | Hard rule-based guardrails override LLM for **burning smell/smoke/gas (`P0_URGENT`)** and **DND (`do_not_call = true`)** before any retry or dial. |
| **RAG uncertainty / missing price** | Strict similarity threshold + abstention prompt → never invent repair costs; always escalate to `human_handoff`. |
