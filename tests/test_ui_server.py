"""Smoke and end-to-end tests for the interactive dual-UI HTTP server."""

from __future__ import annotations

import json
import urllib.request
from typing import Any

import pytest

from voice_agent.config import Settings
from voice_agent.ui_server import VoiceAgentUIServer


@pytest.fixture
def ui_server():
    settings = Settings(llm_provider="mock", db_backend="memory", service_date="2026-12-27")
    server = VoiceAgentUIServer(settings, host="127.0.0.1", port=0)
    server.start_background()
    try:
        yield server
    finally:
        server.shutdown()


def _get(url: str) -> tuple[int, str, str]:
    with urllib.request.urlopen(url, timeout=10) as resp:
        return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8")


def _post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_ndjson(url: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def test_static_assets_and_state(ui_server: VoiceAgentUIServer) -> None:
    status, ctype, html = _get(f"{ui_server.url}/")
    assert status == 200 and "text/html" in ctype
    assert "Interactive Phone Simulator" in html
    assert "Live LangGraph Workflow" in html

    status_css, ctype_css, _ = _get(f"{ui_server.url}/styles.css")
    assert status_css == 200 and "text/css" in ctype_css

    status_js, ctype_js, _ = _get(f"{ui_server.url}/app.js")
    assert status_js == 200 and "javascript" in ctype_js

    _, _, state_raw = _get(f"{ui_server.url}/api/state")
    state = json.loads(state_raw)
    assert state["config"]["llm_provider"] == "mock"
    assert state["config"]["db_backend"] == "memory"
    assert len(state["visits"]) == 10
    assert len(state["technicians"]) == 3
    assert len(state["waiting_list"]) == 4
    assert len(state["presets"]) == 8
    assert len(state["predecided_replies"]) >= 10


def test_two_phase_interactive_call_and_rag(ui_server: VoiceAgentUIServer) -> None:
    # Step 0: Receive call for VIS-001
    evts = _post_ndjson(f"{ui_server.url}/api/call/start", {"visit_id": "VIS-001", "speed": "instant"})
    done = evts[-1]["result"]
    assert done["phase"] == "ringing"

    # Step A: Press 1 -> pauses right before detail_agent
    evts = _post_ndjson(
        f"{ui_server.url}/api/call/dtmf",
        {"visit_id": "VIS-001", "answered": True, "dtmf_input": "1", "speed": "instant"},
    )
    done = evts[-1]["result"]
    assert done["phase"] == "awaiting_reply"
    assert done["step"]["node"] == "calling_agent"

    # Step B: Send English confirm + warranty question -> triggers RAG and confirms
    evts = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {
            "visit_id": "VIS-001",
            "dtmf_input": "1",
            "customer_message": "AC is not cooling, near Jayanagar BDA Complex. 9 to 11 AM works. Is there a warranty on repairs?",
            "speed": "instant",
        },
    )
    nodes_emitted = [e["step"]["node"] for e in evts if e["type"] == "node_update"]
    assert nodes_emitted == ["detail_agent", "rag_node", "decision_agent"]
    rec = evts[-1]["result"]["record"]
    assert rec["decision_status"] == "confirmed"
    assert rec["rag_result"]["answered"] is True
    assert "30-day" in rec["rag_result"]["answer"]
    assert rec["mongo_docs"] is not None


def test_all_presets_dnd_suppression_and_failure_injection(ui_server: VoiceAgentUIServer) -> None:
    expected_statuses = {
        1: "wrong_key_retry",
        2: "no_answer_retry",
        3: "cancelled_retracted",
        4: "human_handoff",
        5: "human_handoff",
        6: "escalated_urgent",
        7: "human_handoff",
        8: "dnd_opt_out",
    }
    for case_num, expected in expected_statuses.items():
        evts = _post_ndjson(
            f"{ui_server.url}/api/preset/run",
            {"case_number": case_num, "use_fresh_snapshot": True, "speed": "instant"},
        )
        rec = evts[-1]["result"]["record"]
        assert rec["decision_status"] == expected, f"Case {case_num} mismatch"

    # After Case 8, VIS-010 customer has DND=true; calling again must suppress immediately.
    suppressed = _post_ndjson(f"{ui_server.url}/api/call/start", {"visit_id": "VIS-010", "speed": "instant"})
    done = suppressed[-1]["result"]
    assert done["phase"] == "completed"
    assert done["dnd_suppressed"] is True
    assert done["record"]["decision_status"] == "dnd_opt_out"

    # Simulate 504 timeout failure injection at detail_agent without crashing server.
    _post_json(f"{ui_server.url}/api/reset", {})
    err_evts = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {
            "visit_id": "VIS-001",
            "dtmf_input": "1",
            "customer_message": "AC not cooling",
            "inject_failure": "detail_llm_timeout",
            "speed": "instant",
        },
    )
    assert any(e["type"] == "node_error" for e in err_evts)
    assert err_evts[-1]["result"]["record"]["error"]["type"] == "RuntimeError"


def test_cancel_waitlist_and_batch_simulation(ui_server: VoiceAgentUIServer) -> None:
    # Cancel VIS-003 (frees TECH-01 11:00-13:00), then promote waitlist
    evts = _post_ndjson(
        f"{ui_server.url}/api/call/dtmf",
        {"visit_id": "VIS-003", "answered": True, "dtmf_input": "2", "speed": "instant"},
    )
    assert evts[-1]["result"]["record"]["decision_status"] == "cancelled"

    wl = _post_json(f"{ui_server.url}/api/waitlist/fill", {})
    assert any(w["status"] == "promoted" for w in wl["outcomes"])

    # Full 10-visit batch + 4 waitlist with zero double bookings
    batch = _post_ndjson(f"{ui_server.url}/api/batch/run", {"speed": "instant"})
    res = batch[-1]["result"]
    assert res["records_count"] == 10
    assert res["state"]["metrics"]["double_bookings"] == 0
    promoted = [w for w in res["waitlist_outcomes"] if w["status"] == "promoted"]
    assert len(promoted) == 3


def test_multiturn_detail_collection_and_recall_idempotent(ui_server: VoiceAgentUIServer) -> None:
    # Start VIS-001 and press 1
    _post_ndjson(f"{ui_server.url}/api/call/start", {"visit_id": "VIS-001", "speed": "instant"})
    _post_ndjson(
        f"{ui_server.url}/api/call/dtmf",
        {"visit_id": "VIS-001", "answered": True, "dtmf_input": "1", "speed": "instant"},
    )

    # Turn 1: Only gives problem ("my ac is not cooling") -> must NOT auto-book!
    t1 = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {"visit_id": "VIS-001", "dtmf_input": "1", "customer_message": "my ac is not cooling", "speed": "instant"},
    )[-1]["result"]
    assert t1["phase"] == "needs_details"
    assert t1["record"]["decision_status"] == "needs_details"
    assert t1["record"]["decision_result"]["missing_fields"] == ["address_landmark", "preferred_slot"]
    assert t1["state"]["metrics"]["final_schedule_total"] == 0

    # Turn 2: Bare landmark -> still needs slot
    t2 = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {"visit_id": "VIS-001", "dtmf_input": "1", "customer_message": "Indiranagar Metro", "speed": "instant"},
    )[-1]["result"]
    assert t2["phase"] == "needs_details"
    assert t2["record"]["extracted_details"]["address_landmark"] == "Indiranagar Metro"
    assert t2["record"]["decision_result"]["missing_fields"] == ["preferred_slot"]
    assert t2["state"]["metrics"]["final_schedule_total"] == 0

    # Turn 3: Confirm slot -> now books atomically!
    t3 = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {"visit_id": "VIS-001", "dtmf_input": "1", "customer_message": "Same slot works — 09:00-11:00", "speed": "instant"},
    )[-1]["result"]
    assert t3["phase"] == "completed"
    assert t3["record"]["decision_status"] == "confirmed"
    assert t3["record"]["decision_result"]["assigned_technician_id"] == "TECH-01"
    assert t3["state"]["metrics"]["final_schedule_total"] == 1

    # Re-calling already-confirmed VIS-001 must NOT trigger fake DuplicateSlotError
    _post_ndjson(f"{ui_server.url}/api/call/start", {"visit_id": "VIS-001", "speed": "instant"})
    _post_ndjson(
        f"{ui_server.url}/api/call/dtmf",
        {"visit_id": "VIS-001", "answered": True, "dtmf_input": "1", "speed": "instant"},
    )
    recall = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {
            "visit_id": "VIS-001",
            "dtmf_input": "1",
            "customer_message": "मेरे वॉटर प्यूरीफायर से पानी टपक रहा है। पता लैंडमार्क: शिव मंदिर के पास, गेट 2। सुबह 9 से 11 बजे ठीक रहेगा।",
            "speed": "instant",
        },
    )[-1]["result"]
    assert recall["phase"] == "completed"
    assert recall["record"]["decision_status"] == "confirmed"
    assert recall["record"]["human_handoff"] is False
    assert recall["state"]["metrics"]["final_schedule_total"] == 1
    assert recall["state"]["metrics"]["double_bookings"] == 0

    # Cancelling an already-confirmed visit removes its row from final_schedule
    cancel = _post_ndjson(
        f"{ui_server.url}/api/call/dtmf",
        {"visit_id": "VIS-001", "answered": True, "dtmf_input": "2", "speed": "instant"},
    )[-1]["result"]
    assert cancel["record"]["decision_status"] == "cancelled"
    assert cancel["state"]["metrics"]["final_schedule_total"] == 0


def test_full_slot_and_ambiguous_slot_end_to_end_reschedule(ui_server: VoiceAgentUIServer) -> None:
    # Case 5: Full slot 11:00-13:00 -> open slots listed in voice reply AND offered interactively
    c5 = _post_ndjson(
        f"{ui_server.url}/api/preset/run",
        {"case_number": 5, "use_fresh_snapshot": True, "speed": "instant"},
    )[-1]["result"]
    assert c5["phase"] == "offering_alternatives"
    assert c5["record"]["handoff_category"] == "slot_full"
    assert "09:00-11:00" in c5["record"]["final_message"]
    assert "Amit Verma" in c5["record"]["final_message"]

    # Customer clicks open alternative slot 09:00-11:00 -> rescheduled & confirmed!
    done = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {"visit_id": "VIS-009", "dtmf_input": "3", "customer_message": "Okay, please book 09:00-11:00", "speed": "instant"},
    )[-1]["result"]
    assert done["phase"] == "completed"
    assert done["record"]["decision_status"] == "confirmed"
    assert done["record"]["decision_result"]["assigned_slot"] == "09:00-11:00"
    assert done["record"]["decision_result"]["assigned_technician_id"] == "TECH-03"
    assert done["state"]["metrics"]["human_handoffs"] == 0
    vis9 = next(v for v in done["state"]["visits"] if v["visit_id"] == "VIS-009")
    assert vis9["scheduled_slot"] == "09:00-11:00"
    assert vis9["assigned_technician_id"] == "TECH-03"

    # Case 4: Ambiguous time -> pick open slot -> still asks missing problem/landmark -> completes!
    c4 = _post_ndjson(
        f"{ui_server.url}/api/preset/run",
        {"case_number": 4, "use_fresh_snapshot": True, "speed": "instant"},
    )[-1]["result"]
    assert c4["phase"] == "offering_alternatives"
    assert "09:00-11:00" in c4["record"]["final_message"]

    pick = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {"visit_id": "VIS-009", "dtmf_input": "3", "customer_message": "Okay, please book 09:00-11:00", "speed": "instant"},
    )[-1]["result"]
    assert pick["phase"] == "needs_details"
    assert set(pick["record"]["decision_result"]["missing_fields"]) == {"appliance_problem", "address_landmark"}

    finish = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {
            "visit_id": "VIS-009",
            "dtmf_input": "3",
            "customer_message": "AC filter cleaning needed, near Koramangala BDA park.",
            "speed": "instant",
        },
    )[-1]["result"]
    assert finish["phase"] == "completed"
    assert finish["record"]["decision_status"] == "confirmed"
    assert finish["record"]["decision_result"]["assigned_slot"] == "09:00-11:00"


def test_rag_answer_preserved_during_missing_details_followup(ui_server: VoiceAgentUIServer) -> None:
    _post_ndjson(f"{ui_server.url}/api/call/start", {"visit_id": "VIS-001", "speed": "instant"})
    _post_ndjson(
        f"{ui_server.url}/api/call/dtmf",
        {"visit_id": "VIS-001", "answered": True, "dtmf_input": "1", "speed": "instant"},
    )
    resp = _post_ndjson(
        f"{ui_server.url}/api/call/reply",
        {
            "visit_id": "VIS-001",
            "dtmf_input": "1",
            "customer_message": "My AC is not cooling. Is there a warranty on repairs?",
            "speed": "instant",
        },
    )[-1]["result"]
    assert resp["phase"] == "needs_details"
    assert resp["record"]["rag_result"]["answered"] is True
    assert "30-day" in resp["record"]["final_message"]
    assert "address landmark" in resp["record"]["final_message"].lower()


def test_wrong_key_keeps_buttons_open_and_saves_every_attempt(ui_server: VoiceAgentUIServer) -> None:
    # Start VIS-006 and press 7 -> saves attempt 1 AND keeps IVR open in dtmf_retry
    _post_ndjson(f"{ui_server.url}/api/call/start", {"visit_id": "VIS-006", "speed": "instant"})
    r1 = _post_ndjson(
        f"{ui_server.url}/api/call/dtmf",
        {"visit_id": "VIS-006", "answered": True, "dtmf_input": "7", "speed": "instant"},
    )[-1]["result"]
    assert r1["phase"] == "dtmf_retry"
    assert r1["record"]["call_outcome"] == "wrong_key"
    assert r1["record"]["decision_status"] == "wrong_key_retry"
    assert "attempt 1 of 2 saved" in r1["record"]["final_message"].lower()
    assert r1["pending_call"]["attempt_number"] == 2

    # Pressing 7 a second time hits max retries -> saves attempt 2 and closes call cleanly
    r2 = _post_ndjson(
        f"{ui_server.url}/api/call/dtmf",
        {"visit_id": "VIS-006", "answered": True, "dtmf_input": "7", "speed": "instant"},
    )[-1]["result"]
    assert r2["phase"] == "completed"
    assert r2["record"]["call_outcome"] == "wrong_key"
    assert "2 of 2" in r2["record"]["final_message"]
    assert r2["record"]["call_id"].endswith("-A2")
    assert r1["record"]["call_id"] != r2["record"]["call_id"]

    # Case 1 preset also opens retry buttons; customer recovers by pressing 1 -> moves to awaiting_reply
    c1 = _post_ndjson(
        f"{ui_server.url}/api/preset/run",
        {"case_number": 1, "use_fresh_snapshot": True, "speed": "instant"},
    )[-1]["result"]
    assert c1["phase"] == "dtmf_retry"
    recover = _post_ndjson(
        f"{ui_server.url}/api/call/dtmf",
        {"visit_id": "VIS-006", "answered": True, "dtmf_input": "1", "speed": "instant"},
    )[-1]["result"]
    assert recover["phase"] == "awaiting_reply"
    assert recover["pending_call"]["attempt_number"] == 2
    assert any(t["speaker"] == "customer_dtmf" and "7" in t["text"] for t in recover["pending_call"]["transcript"])
    assert any(t["speaker"] == "customer_dtmf" and "1" in t["text"] for t in recover["pending_call"]["transcript"])
