# Home Appliance Repair — Voice AI Confirmation Agent

An AI/ML multi-agent system that calls customers with repair visits booked for tomorrow, confirms/cancels/reschedules appointments, collects repair details in **English, Hindi, or Hinglish**, answers grounded FAQ/pricing questions via **RAG**, builds tomorrow's technician schedule with **zero double bookings**, fills freed slots from the waiting list, and routes unclear or urgent cases to a human.

---

## Quick Overview

| Assignment Item | Where to Find It |
|---|---|
| **Task 1 — Calling Agent** (1/2/3, replies, `no_answer`, `wrong_key`, DND) | [`src/voice_agent/agents/calling_agent.py`](src/voice_agent/agents/calling_agent.py) |
| **Task 2 — Detail Agent** (Hindi/Hinglish/English → structured JSON) | [`src/voice_agent/agents/detail_agent.py`](src/voice_agent/agents/detail_agent.py) |
| **Task 3 — Decision Agent** (schedule, waitlist fill, human handoff, 1-line reasons) | [`src/voice_agent/agents/decision_agent.py`](src/voice_agent/agents/decision_agent.py) |
| **Task 4 — One-Page Integration Design** (no code: APIs, webhooks, DB, failures) | [`docs/integration_design.md`](docs/integration_design.md) · [`docs/integration_design.png`](docs/integration_design.png) · [`docs/integration_design.pdf`](docs/integration_design.pdf) |
| **LangGraph Workflow & Flow Diagram** | [`src/voice_agent/graph.py`](src/voice_agent/graph.py) · [`docs/flow_diagram.md`](docs/flow_diagram.md) · [`docs/flow_diagram.png`](docs/flow_diagram.png) |
| **RAG (FAQ + Price List + Abstention Guard)** | [`src/voice_agent/rag.py`](src/voice_agent/rag.py) · [`data/knowledge_base/`](data/knowledge_base/) |
| **PostgreSQL Schema & Schedule Query** | [`db/postgres/schema.sql`](db/postgres/schema.sql) · [`db/postgres/queries.sql`](db/postgres/queries.sql) |
| **MongoDB Sample Doc & Human-Handoff Query** | [`db/mongo/sample_document.json`](db/mongo/sample_document.json) · [`db/mongo/queries.js`](db/mongo/queries.js) |
| **8 Required Test Case Results** | [`outputs/test_case_results.md`](outputs/test_case_results.md) · [`outputs/test_case_results.json`](outputs/test_case_results.json) |
| **Full 10-Visit + 4-Waitlist Batch Schedule** | [`outputs/batch_schedule.md`](outputs/batch_schedule.md) · [`outputs/batch_schedule.json`](outputs/batch_schedule.json) |
| **10 Bilingual Fine-Tuning JSONL Samples** | [`data/fine_tuning/detail_extraction_samples.jsonl`](data/fine_tuning/detail_extraction_samples.jsonl) |
| **LangSmith Trace Script (1 Success + 1 Failed)** | [`scripts/generate_langsmith_traces.py`](scripts/generate_langsmith_traces.py) · [`outputs/traces/`](outputs/traces/) |
| **Interactive Dual-UI Simulator** (Customer Phone + Live LangGraph Console) | [`scripts/run_interactive_ui.py`](scripts/run_interactive_ui.py) · [`src/voice_agent/ui_server.py`](src/voice_agent/ui_server.py) · [`src/voice_agent/ui/`](src/voice_agent/ui/) |
| **Automated Test Suite** (14 pytest tests incl. UI E2E) | [`tests/test_graph_and_cases.py`](tests/test_graph_and_cases.py) · [`tests/test_jsonl_schema.py`](tests/test_jsonl_schema.py) · [`tests/test_ui_server.py`](tests/test_ui_server.py) |

---

## Architecture (LangGraph)

![LangGraph Flow Diagram](docs/flow_diagram.png)

- **StateGraph (`VoiceAgentState`)** links `calling_agent` → `detail_agent` → `rag_node` (conditional, only when customer asks a question) → `decision_agent` → `human_handoff` (conditional, on unclear/urgent/full/unknown/retry/DND cases).
- **LangChain** drives `ChatPromptTemplate`, provider switching (`mock` / `ollama` / `openai` / `gemini`), and strict Pydantic `.with_structured_output(ExtractedDetails)` (with safe JSON extraction fallback for smaller local models).
- **Multi-Turn Detail Collection (`needs_details`)**: if a customer confirms/reschedules without all three required fields (`appliance_problem`, `address_landmark`, `preferred_slot`), `decision_agent` refuses to auto-book, answers any grounded RAG question first, and asks only for the missing field(s) — carrying collected details forward across turns (including bare landmarks during follow-ups and `"same slot"` confirmations).
- **DTMF Retry Handling (`MAX_DTMF_RETRIES=2`)**: invalid keys (e.g. `7`) save every `wrong_key` response to the DB (`attempt_number=1`, `2`, …) and re-prompt `1`/`2`/`3` while retries remain; pressing a valid key recovers smoothly, and hitting max retries escalates cleanly (`P3_CALLBACK`).
- **Defense-in-Depth Guardrails**: even when a live LLM is active, deterministic rule checks guarantee safety hazards (`burning smell`, `smoke`, `sparks`, `जलने की बदबू`, `धुआं`) and DND requests (`do not call me again`, `कॉल मत करो`) can never be silently missed.
- **RAG Abstention**: retrieves from [`faq.md`](data/knowledge_base/faq.md) and [`price_list.md`](data/knowledge_base/price_list.md). Unknown repair costs (not in the price list) or low-similarity questions never hallucinate — the agent states it does not know and hands off to a human.
- **Actionable Slot Alternatives**: when a requested slot is full (`slot_full`), vague (`ambiguous_slot`), or hits a race conflict, the agent lists real open `slot (Technician)` alternatives directly in the customer reply and offers them for selection in the UI.

---

## Project Structure

```text
.
├── data/
│   ├── fine_tuning/detail_extraction_samples.jsonl   # 10 bilingual JSONL samples
│   ├── knowledge_base/{faq.md, price_list.md}        # RAG source documents
│   └── seed/{seed_data.json, simulated_batch_calls.json}
├── db/
│   ├── postgres/{schema.sql, queries.sql}            # PostgreSQL schema & reporting SQL
│   └── mongo/{sample_document.json, queries.js}      # MongoDB sample & handoff query
├── docs/                                             # Flow diagram & Task 4 integration design
├── outputs/                                          # Batch schedule, 8 test outputs, traces
├── scripts/
│   ├── run_interactive_ui.py                         # Launch side-by-side Customer + Agent UI
│   ├── run_simulation.py                             # 10-visit + 4-waitlist batch run
│   ├── run_test_cases.py                             # All 8 required test cases
│   ├── demo_db_queries.py                            # Demo SQL & Mongo queries
│   ├── seed_db.py                                    # Seed real PostgreSQL + MongoDB
│   ├── generate_langsmith_traces.py                  # 1 success + 1 failed LangSmith trace
│   └── generate_diagrams.py                          # Render flow & integration PNG/PDF
├── src/voice_agent/
│   ├── agents/{calling_agent, detail_agent, decision_agent, human_handoff}.py
│   ├── db/{base, memory_store, postgres_store, mongo_store}.py
│   ├── ui/{index.html, styles.css, app.js}           # Dual-UI frontend (vanilla HTML/CSS/JS)
│   ├── ui_server.py                                  # Stdlib HTTP + NDJSON streaming backend
│   ├── config.py · graph.py · llm.py · rag.py · runner.py · schemas.py
├── tests/
│   ├── test_graph_and_cases.py
│   ├── test_jsonl_schema.py
│   └── test_ui_server.py                             # End-to-end UI server & retry tests
├── docker-compose.yml · pyproject.toml · requirements.txt · .env.example
```

---

## Database Design: Why PostgreSQL vs MongoDB?

| Database | Data Stored | Why It Belongs Here |
|---|---|---|
| **PostgreSQL** | `customers` (incl. `do_not_call`), `technicians`, `visits`, `waiting_list`, `call_responses`, `final_schedule` | Needs **ACID transactions**, **foreign keys**, **strict relational schemas**, structured **SQL JOIN reporting** (tomorrow's schedule by technician), and **hard uniqueness constraints** so a technician slot can never be booked twice. |
| **MongoDB** | `call_transcripts`, `extracted_json`, `agent_decision_logs` | Stores **variable-length multilingual conversations** (English/Hindi/Hinglish), **evolving LLM JSON outputs** (fields/confidence/RAG evidence change over time without `ALTER TABLE` migrations), and **append-heavy audit/handoff logs** queried flexibly via `{ human_handoff: true }`. |

Both databases share `call_id` (saved as `call_responses.mongo_log_ref` in PostgreSQL) for instant cross-store traceability.

### How Double Booking Is Prevented (Two Layers)
1. **Application check:** `find_available_technicians()` excludes any technician already holding an active visit or `final_schedule` entry for `(service_date, time_slot)` AND checks appliance skill match.
2. **Database hard guarantee:**
   - `CONSTRAINT uq_final_schedule_tech_slot UNIQUE (service_date, technician_id, time_slot)` in `final_schedule`
   - Partial unique index `uq_active_visit_tech_slot` on `visits` where status is active
   - Row-level lock `SELECT technician_id FROM technicians WHERE technician_id = %s FOR UPDATE` inside `book_final_schedule()` so concurrent workers serialize cleanly and PostgreSQL raises `SQLSTATE 23505` on any race — caught and converted to `DuplicateSlotError` → human escalation.
   - Re-confirming or rescheduling the **same** `visit_id` updates its `final_schedule` row atomically (and cancellations/retractions/DND call `release_final_schedule_for_visit()`), while any **different** visit targeting an occupied `(technician_id, time_slot)` is always blocked.

---

## Setup Steps

### 1. Create Virtual Environment & Install Dependencies
```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
Copy-Item .env.example .env
```
*(Standard `python -m venv .venv` + `.venv\Scripts\pip install -r requirements.txt` also works.)*

### 2. Zero-Setup Mode (Works Immediately — No Docker or API Key Required)
The default `.env` uses:
- `LLM_PROVIDER=mock` (deterministic bilingual extraction for repeatable tests)
- `DB_BACKEND=memory` (embedded SQLite mirror enforcing the same `FOREIGN KEY` and `UNIQUE` slot constraints + in-memory Mongo collection mirror)

Run everything:
```powershell
.venv\Scripts\pytest.exe -v                               # 14 automated tests (incl. UI E2E)
.venv\Scripts\python.exe scripts\run_simulation.py        # 10-visit + 4-waitlist batch run
.venv\Scripts\python.exe scripts\run_test_cases.py        # All 8 required assignment cases
.venv\Scripts\python.exe scripts\demo_db_queries.py       # SQL & MongoDB demo queries
.venv\Scripts\python.exe scripts\generate_langsmith_traces.py
.venv\Scripts\python.exe scripts\generate_diagrams.py
.venv\Scripts\python.exe scripts\run_interactive_ui.py    # Interactive Dual-UI at http://127.0.0.1:8765
```

### 3. Interactive Dual-UI Simulator (Customer Phone ↔ Live Agent Console)
Instead of only reading terminal output, you can act as the customer on a **Smartphone UI (left)** and watch the real compiled LangGraph workflow execute live on the **Agent Ops Console (right)**. It uses Python's built-in `ThreadingHTTPServer` + vanilla HTML/CSS/JS (**no extra dependencies**).

**Quick Launch (Safe `mock` + `memory` Sandbox — auto-opens your browser):**
```powershell
.venv\Scripts\python.exe scripts\run_interactive_ui.py
```
By default, it starts at **http://127.0.0.1:8765** with `LLM_PROVIDER=mock` and `DB_BACKEND=memory` so it works immediately with zero API cost and **never modifies** your live Docker PostgreSQL/MongoDB data.

**Optional CLI Flags:**
```powershell
# Use LLM_PROVIDER and DB_BACKEND from .env
.venv\Scripts\python.exe scripts\run_interactive_ui.py --use-env

# Mix and match backends or change port
.venv\Scripts\python.exe scripts\run_interactive_ui.py --llm ollama --db memory --port 8766

# Skip auto-opening the browser
.venv\Scripts\python.exe scripts\run_interactive_ui.py --no-browser
```

**Stop the Server:** Press `Ctrl+C` in the terminal. If port `8765` ever stays busy:
```powershell
Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
```

**What You Can Do in the UI:**
- **Customer Phone (Left):**
  - Pick any visit (`VIS-001`–`VIS-010`) and click **Receive Confirmation Call**.
  - **Step A (IVR / DTMF):** Press `1` (Confirm), `3` (Reschedule), `2` (Cancel), `7` (Invalid key), **Don't Answer**, **Say "Do Not Call"**, or any key on the expandable dialpad (`0–9, *, #`). Pressing an invalid key saves the attempt and **keeps the IVR buttons open** for retry up to `MAX_DTMF_RETRIES=2` (every attempt saved separately as `...-A1`, `...-A2`).
  - **Step B (Pre-decided replies & custom input):** Clickable EN / Hindi (Devanagari) / Hinglish replies, FAQ warranty, inspection fee (INR 299), unknown repair cost, off-topic FAQ, retraction (*"not home"*), ambiguous time (*"after lunch, maybe"*), full slot `11:00-13:00`, burning smell EN/HI (`P0_URGENT`), DND EN/HI, live open-slot options, optional custom text box, and a **Simulate 504 LLM timeout** toggle.
  - **Multi-turn follow-ups (`needs_details`):** Sending only a problem (e.g. `"my ac is not cooling"`) pauses the call and presents targeted landmark and open-slot chips instead of auto-booking; answering completes the booking atomically.
  - **Alternative open-slot picker (`offering_alternatives`):** On Case 4 (`ambiguous_slot`) or Case 5 (`slot_full`), green **Book `slot` (`Technician`)** buttons let you pick an open timing right on the phone to finish rescheduling (or leave the ticket with a coordinator / cancel).
  - **All 8 Required Test Cases:** One-click preset grid with a **Fresh DB snapshot** toggle (uncheck to test cumulative multi-call state, e.g., DND suppression on repeat calls).
- **Live Agent Console (Right):**
  - **Animated LangGraph SVG:** highlights active nodes, paused/waiting states (`calling_agent` retry, `detail_agent` reply, `decision_agent` missing details), conditional edges taken, escalations, and errors.
  - **5 Tabs:** `Live Trace & JSON` · `Schedule & Waitlist` (4×3 technician capacity matrix + waitlist promotion + `final_schedule`) · `Human Handoffs` (Mongo query mirror) · `DB & Mongo Docs` (10 visits + DND flags + copyable 3-collection JSON) · `Call History`.
  - **Top-Bar Controls:** `Speed` (`Slow` / `Normal` / `Fast` / `Instant` — switch to `Fast` or `Instant` for snappy execution), **Fill Waitlist**, **Run All 10 Calls** (live batch replay), and **Reset**.

### 4. Production-Parity Mode: Real PostgreSQL 16 + MongoDB 7 (Docker)
Start Docker Desktop, then:
```powershell
docker compose up -d
```
Update `.env`:
```env
DB_BACKEND=postgres_mongo
```
Seed and run:
```powershell
.venv\Scripts\python.exe scripts\seed_db.py
.venv\Scripts\python.exe scripts\run_simulation.py
.venv\Scripts\python.exe scripts\demo_db_queries.py
```
Inspect directly with `psql` or `mongosh`:
```powershell
docker exec -it voice-agent-postgres psql -U voiceagent -d repair_service
# Paste queries from db/postgres/queries.sql

docker exec -it voice-agent-mongodb mongosh "mongodb://voiceagent:voiceagent_dev@localhost:27017/repair_service?authSource=admin"
# Paste queries from db/mongo/queries.js
# (From Windows host / Compass, connect to mongodb://voiceagent:voiceagent_dev@localhost:27018/repair_service?authSource=admin)
```

### 5. Optional Live LLM Providers
Set `LLM_PROVIDER` in `.env`:
- **Local Ollama:** `LLM_PROVIDER=ollama` (`OLLAMA_MODEL=qwen2.5:3b`)
- **OpenAI:** `LLM_PROVIDER=openai` + `OPENAI_API_KEY=...`
- **Gemini:** `LLM_PROVIDER=gemini` + `GOOGLE_API_KEY=...`

### 6. LangSmith Tracing (1 Successful + 1 Failed Trace)
1. Create a free account at https://smith.langchain.com and generate an API key.
2. Add to `.env`:
   ```env
   LANGCHAIN_TRACING_V2=true
   LANGSMITH_TRACING=true
   LANGSMITH_API_KEY=lsv2_pt_...
   LANGSMITH_PROJECT=voice-ai-repair-agent
   ```
3. Run:
   ```powershell
   .venv\Scripts\python.exe scripts\generate_langsmith_traces.py
   ```
4. Open LangSmith → project `voice-ai-repair-agent` → filter by tag `langsmith-demo` to share the two public trace links (`status:success` and `status:failed`).

---

## Mock Data & Scenario Summary
- **10 booked visits** for tomorrow (`service_date = today + 1 day` dynamically)
- **3 technicians:** `TECH-01` Rajesh Kumar (`AC`, `Refrigerator`, `Washing Machine`), `TECH-02` Suresh Nair (`Microwave`, `Washing Machine`, `Water Purifier`), `TECH-03` Amit Verma (`AC`, `Refrigerator`, `Microwave`)
- **4 waiting-list customers** (`WL-01`–`WL-04`); `11:00-13:00` and `14:00-16:00` start **3/3 full** so Case 5 triggers real capacity blocking
- **All synthetic data** (placeholder `+91-90000-*` phone numbers; no real customer information).

---

## Required SQL & MongoDB Queries (Demo Cheat Sheet)
- **PostgreSQL (Tomorrow's schedule by technician):** see [`db/postgres/queries.sql`](db/postgres/queries.sql)
- **MongoDB (Cases sent to a human):**
  ```javascript
  db.agent_decision_logs.find(
    { human_handoff: true },
    { _id: 0, call_id: 1, visit_id: 1, customer_id: 1, handoff_priority: 1, handoff_category: 1, decision_status: 1, decision_reason: 1 }
  ).sort({ handoff_priority: 1, created_at: -1 });
  ```
