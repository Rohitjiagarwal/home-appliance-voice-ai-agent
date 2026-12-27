"""Interactive dual-UI web server wrapping the real LangGraph Voice AI Agent.

Serves a side-by-side Customer Phone UI and Live Agent Workflow Console with zero
external web-framework dependencies (uses Python stdlib ThreadingHTTPServer).

All SQLite / LangGraph / DocumentStore work runs on a single dedicated worker
thread so in-memory SQLite connections stay strictly single-threaded while HTTP
requests remain concurrent and responsive.
"""

from __future__ import annotations

import copy
import json
import queue
import threading
import time
import uuid
from concurrent.futures import Future
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from voice_agent.agents.calling_agent import run_calling_agent
from voice_agent.agents.decision_agent import fill_waitlist_slots
from voice_agent.config import Settings
from voice_agent.db import create_stores
from voice_agent.graph import build_voice_agent_graph
from voice_agent.rag import KnowledgeBaseRAG
from voice_agent.runner import REQUIRED_TEST_CASES, load_json, persist_run_to_databases
from voice_agent.schemas import STANDARD_GREETING, VALID_TIME_SLOTS

UI_STATIC_DIR = Path(__file__).resolve().parent / "ui"

ALLOWED_STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/index.html": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/app.js": ("app.js", "application/javascript"),
}

SPEED_DELAY_MS = {
    "slow": 1000,
    "normal": 550,
    "fast": 220,
    "instant": 0,
}

# Pre-decided customer replies covering every mock permutation in the repo.
PREDECIDED_REPLIES: list[dict[str, Any]] = [
    {
        "id": "happy_en_warranty",
        "group": "Happy Path",
        "label": "Confirm + FAQ Warranty (EN)",
        "tag": "RAG answers",
        "tag_tone": "emerald",
        "recommended_dtmf": ["1"],
        "recommended_visit": "VIS-001",
        "message": (
            "Yes confirmed. My AC is not cooling and water is dripping inside. "
            "Landmark: opposite Jayanagar BDA Complex. 9 to 11 AM works well. "
            "Also, is there a warranty on repairs?"
        ),
    },
    {
        "id": "happy_hi",
        "group": "Happy Path",
        "label": "Hindi Devanagari Confirm (HI)",
        "tag": "hi · Devanagari",
        "tag_tone": "blue",
        "recommended_dtmf": ["1"],
        "recommended_visit": "VIS-002",
        "message": (
            "मेरे वॉटर प्यूरीफायर से पानी टपक रहा है। "
            "पता लैंडमार्क: शिव मंदिर के पास, गेट 2। सुबह 9 से 11 बजे ठीक रहेगा।"
        ),
    },
    {
        "id": "happy_hinglish",
        "group": "Happy Path",
        "label": "Hinglish Confirm (HI-EN)",
        "tag": "hinglish",
        "tag_tone": "blue",
        "recommended_dtmf": ["1"],
        "recommended_visit": "VIS-005",
        "message": (
            "AC cooling bilkul nahi kar raha hai, Indiranagar Metro station ke paas, "
            "11 se 1 baje aa jaiye."
        ),
    },
    {
        "id": "happy_en_inspection_fee",
        "group": "Happy Path",
        "label": "Ask Inspection / Visit Fee",
        "tag": "RAG answers INR 299",
        "tag_tone": "emerald",
        "recommended_dtmf": ["1"],
        "recommended_visit": "VIS-001",
        "message": (
            "My AC is not cooling, near BTM Layout 2nd Stage. 9 to 11 AM works. "
            "What is the inspection fee?"
        ),
    },
    {
        "id": "retract_not_home",
        "group": "Conflicts & Edge Cases",
        "label": "Actually, I will not be home",
        "tag": "Case 3 · frees slot",
        "tag_tone": "amber",
        "recommended_dtmf": ["1"],
        "recommended_visit": "VIS-004",
        "message": "Actually, I will not be home tomorrow.",
    },
    {
        "id": "ambiguous_after_lunch",
        "group": "Conflicts & Edge Cases",
        "label": "Sometime after lunch, maybe",
        "tag": "Case 4 · P2_CLARIFY",
        "tag_tone": "amber",
        "recommended_dtmf": ["3", "1"],
        "recommended_visit": "VIS-009",
        "message": "Come sometime after lunch, maybe. AC filter cleaning needed, near Koramangala BDA park.",
    },
    {
        "id": "slot_full_11_1",
        "group": "Conflicts & Edge Cases",
        "label": "Request 11:00–13:00 (Full Slot)",
        "tag": "Case 5 · slot_full",
        "tag_tone": "amber",
        "recommended_dtmf": ["3"],
        "recommended_visit": "VIS-009",
        "message": "Please reschedule my AC check to 11 to 1 PM, near Koramangala BDA park.",
    },
    {
        "id": "safety_burning_en",
        "group": "Safety & Compliance",
        "label": "Burning smell from microwave",
        "tag": "Case 6 · P0_URGENT",
        "tag_tone": "red",
        "recommended_dtmf": ["1"],
        "recommended_visit": "VIS-008",
        "message": (
            "There is a burning smell coming from the microwave whenever I switch it on. "
            "Landmark: near MG Road Metro gate 3, 2 to 4 PM."
        ),
    },
    {
        "id": "safety_burning_hi",
        "group": "Safety & Compliance",
        "label": "Hindi: जलने की बदबू और धुआं",
        "tag": "hi · P0_URGENT",
        "tag_tone": "red",
        "recommended_dtmf": ["1"],
        "recommended_visit": "VIS-010",
        "message": "फ्रिज से जलने की बदबू और धुआं आ रहा है, तुरंत चेक करो।",
    },
    {
        "id": "rag_unknown_cost",
        "group": "RAG Abstention",
        "label": "How much will the repair cost?",
        "tag": "Case 7 · P3_BILLING",
        "tag_tone": "purple",
        "recommended_dtmf": ["1"],
        "recommended_visit": "VIS-005",
        "message": (
            "AC is not cooling, near Indiranagar Metro. 11 to 1 PM works. "
            "How much will the repair cost?"
        ),
    },
    {
        "id": "rag_off_topic",
        "group": "RAG Abstention",
        "label": "Off-topic FAQ (Swiss watches)",
        "tag": "RAG abstains · P2",
        "tag_tone": "purple",
        "recommended_dtmf": ["1"],
        "recommended_visit": "VIS-006",
        "message": (
            "Refrigerator is warm, near JP Nagar 6th Phase. "
            "Do you repair luxury Swiss watches and airplanes?"
        ),
    },
    {
        "id": "dnd_en",
        "group": "Safety & Compliance",
        "label": "Do not call me again",
        "tag": "Case 8 · P4_COMPLIANCE",
        "tag_tone": "slate",
        "recommended_dtmf": ["1", "3"],
        "recommended_visit": "VIS-010",
        "message": "Do not call me again.",
    },
    {
        "id": "dnd_hi",
        "group": "Safety & Compliance",
        "label": "Hindi: दोबारा कॉल मत करो",
        "tag": "hi · DND opt-out",
        "tag_tone": "slate",
        "recommended_dtmf": ["1", "3"],
        "recommended_visit": "VIS-010",
        "message": "कृपया मुझे दोबारा कॉल मत करो।",
    },
]

TEST_CASE_SUMMARIES = {
    1: "Invalid DTMF key → wrong_key_retry (P3_CALLBACK)",
    2: "No answer → no_answer_retry, no blind dispatch",
    3: "DTMF 1 then 'not home' → overrides & frees slot",
    4: "Vague 'after lunch, maybe' → P2_CLARIFY, no guessing",
    5: "Requests 11:00–13:00 (3/3 full) → alternatives offered",
    6: "Burning smell → P0_URGENT unplug safety alert",
    7: "Unknown repair cost → RAG abstains (P3_BILLING)",
    8: "Do not call → DND flag persisted + slot freed",
}

QUICK_LANDMARKS: list[dict[str, str]] = [
    {"label": "Opposite Jayanagar BDA Complex", "message": "Near Jayanagar BDA Complex"},
    {"label": "Indiranagar Metro Station", "message": "Indiranagar Metro station ke paas"},
    {"label": "Koramangala BDA Park", "message": "Near Koramangala BDA park"},
    {"label": "Shiv Mandir Gate 2 (Hindi)", "message": "शिव मंदिर के पास, गेट 2"},
    {"label": "MG Road Metro Gate 3", "message": "Near MG Road Metro gate 3"},
]

QUICK_PROBLEMS_BY_APPLIANCE: dict[str, list[dict[str, str]]] = {
    "AC": [
        {"label": "AC is not cooling", "message": "My AC is not cooling properly"},
        {"label": "Water dripping inside", "message": "Water is dripping inside from the AC"},
        {"label": "Burning smell (P0 Urgent)", "message": "There is a burning smell coming from the AC"},
    ],
    "Refrigerator": [
        {"label": "Fridge not cooling", "message": "My refrigerator is not cooling"},
        {"label": "Freezer frost buildup", "message": "Excess frost buildup in the freezer"},
        {"label": "Burning smell / smoke (P0)", "message": "There is a burning smell and smoke from the fridge"},
    ],
    "Microwave": [
        {"label": "Not heating evenly", "message": "Microwave is not heating evenly"},
        {"label": "Turntable stuck", "message": "Microwave turntable stopped rotating"},
        {"label": "Burning smell (P0 Urgent)", "message": "There is a burning smell coming from the microwave"},
    ],
    "Washing Machine": [
        {"label": "Not draining water", "message": "Washing machine water is not draining"},
        {"label": "Loud noise on spin", "message": "Washing machine makes a loud noise during spin"},
        {"label": "Burning smell (P0 Urgent)", "message": "There is a burning smell from the washing machine"},
    ],
    "Water Purifier": [
        {"label": "Water leaking (Hindi)", "message": "मेरे वॉटर प्यूरीफायर से पानी टपक रहा है"},
        {"label": "Low water output", "message": "Water purifier has very slow water output"},
        {"label": "Burning smell (P0 Urgent)", "message": "There is a burning smell from the water purifier"},
    ],
}

NODE_DESCRIPTIONS = {
    "calling_agent": "Task 1: Plays IVR greeting, checks DND flag, handles DTMF 1/2/3/invalid & no_answer.",
    "detail_agent": "Task 2: Extracts Hindi/Hinglish/English text into ExtractedDetails JSON + guardrails.",
    "rag_node": "RAG Node: TF-IDF retrieval over faq.md & price_list.md with strict abstention.",
    "decision_agent": "Task 3: Slot availability, safety/DND rules, atomic booking, 1-line reason.",
    "human_handoff": "Escalation Node: Creates prioritized ticket (P0_URGENT to P4_COMPLIANCE).",
}


class _SingleThreadExecutor:
    """Runs all stateful SQLite + LangGraph calls on one dedicated thread."""

    def __init__(self) -> None:
        self._tasks: queue.Queue[tuple[Callable[[], Any], Future[Any]] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="voice-agent-worker", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while True:
            item = self._tasks.get()
            if item is None:
                break
            fn, fut = item
            try:
                fut.set_result(fn())
            except BaseException as exc:
                fut.set_exception(exc)

    def run(self, fn: Callable[[], Any]) -> Any:
        fut: Future[Any] = Future()
        self._tasks.put((fn, fut))
        return fut.result()

    def stop(self) -> None:
        self._tasks.put(None)
        self._thread.join(timeout=2.0)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _compact_node_summary(node: str, update: dict[str, Any]) -> dict[str, Any]:
    """Extract clean human-readable highlights for each LangGraph node update."""
    audit_list = update.get("audit_events") or []
    last_audit = audit_list[-1] if audit_list else {}
    if node == "calling_agent":
        cr = update.get("calling_result") or {}
        return {
            "event": last_audit.get("event", cr.get("call_outcome")),
            "outcome": cr.get("call_outcome"),
            "dtmf": cr.get("raw_dtmf_input"),
            "route_next": update.get("route_next"),
            "free_slot": cr.get("free_slot", False),
            "retry_required": cr.get("retry_required", False),
            "reply": cr.get("reply_message", ""),
        }
    if node == "detail_agent":
        ex = update.get("extracted_details") or {}
        return {
            "event": last_audit.get("event", "extracted_json"),
            "mode": last_audit.get("mode", "mock_deterministic"),
            "language": ex.get("language"),
            "preferred_slot": ex.get("preferred_slot"),
            "slot_ambiguous": ex.get("slot_ambiguous"),
            "override_intent": ex.get("override_intent"),
            "safety_hazard": ex.get("safety_hazard"),
            "do_not_call": ex.get("do_not_call"),
            "customer_question": ex.get("customer_question"),
            "confidence": ex.get("confidence"),
            "route_next": update.get("route_next"),
        }
    if node == "rag_node":
        rag = update.get("rag_result") or {}
        return {
            "event": last_audit.get("event", "rag_lookup"),
            "question": rag.get("question"),
            "answered": rag.get("answered"),
            "top_score": rag.get("top_score"),
            "sources": rag.get("sources") or [],
            "escalate_to_human": rag.get("escalate_to_human"),
            "answer": rag.get("answer"),
        }
    if node == "decision_agent":
        dec = update.get("decision_result") or {}
        return {
            "event": dec.get("decision_status"),
            "decision_status": dec.get("decision_status"),
            "assigned_technician_id": dec.get("assigned_technician_id"),
            "assigned_slot": dec.get("assigned_slot"),
            "slot_freed": dec.get("slot_freed"),
            "human_handoff": dec.get("human_handoff"),
            "handoff_priority": dec.get("handoff_priority"),
            "handoff_category": dec.get("handoff_category"),
            "missing_fields": dec.get("missing_fields") or [],
            "decision_reason": dec.get("decision_reason"),
            "route_next": update.get("route_next"),
            "alternative_slots": dec.get("alternative_slots") or [],
        }
    if node == "human_handoff":
        ticket = update.get("handoff_ticket") or {}
        return {
            "event": "ticket_created",
            "ticket_id": ticket.get("ticket_id"),
            "priority": ticket.get("priority"),
            "category": ticket.get("category"),
            "recommended_action": ticket.get("recommended_action"),
        }
    return {"event": "update"}


def _merge_state_update(acc: dict[str, Any], update: dict[str, Any]) -> None:
    """Apply a LangGraph node update using the same append reducer for lists."""
    for key, val in update.items():
        if key in ("transcript", "audit_events"):
            acc[key] = [*(acc.get(key) or []), *(val or [])]
        else:
            acc[key] = val


def _build_initial_state(
    *,
    visit: dict[str, Any],
    answered: bool,
    dtmf_input: str | None,
    customer_message: str,
    run_id: str | None = None,
    call_id: str | None = None,
    attempt_number: int = 1,
    max_dtmf_retries: int = 2,
    inject_failure: str | None = None,
    previous_extracted: dict[str, Any] | None = None,
    expected_fields: list[str] | None = None,
    require_complete_details: bool = True,
) -> dict[str, Any]:
    return {
        "run_id": run_id or f"ui-{uuid.uuid4().hex[:8]}",
        "call_id": call_id or f"CALL-{visit['visit_id']}-{uuid.uuid4().hex[:5].upper()}",
        "service_date": visit["service_date"],
        "visit_id": visit["visit_id"],
        "customer_id": visit["customer_id"],
        "customer_name": visit["customer_name"],
        "customer_phone": visit["customer_phone"],
        "appliance_type": visit["appliance_type"],
        "scheduled_slot": visit["scheduled_slot"],
        "assigned_technician_id": visit["assigned_technician_id"],
        "attempt_number": attempt_number,
        "max_dtmf_retries": max_dtmf_retries,
        "customer_dnd_active": bool(visit.get("do_not_call", False)),
        "answered": answered,
        "dtmf_input": dtmf_input,
        "customer_message": customer_message,
        "inject_failure": inject_failure,
        "previous_extracted": previous_extracted,
        "expected_fields": list(expected_fields or []),
        "require_complete_details": require_complete_details,
        "transcript": [],
        "audit_events": [],
    }


def _slot_label_words(slot: str) -> str:
    mapping = {
        "09:00-11:00": "9 to 11 AM",
        "11:00-13:00": "11 to 1 PM",
        "14:00-16:00": "2 to 4 PM",
        "16:00-18:00": "4 to 6 PM",
    }
    return mapping.get(slot, slot)


class InteractiveSession:
    """Stateful interactive Voice AI simulation session backed by the real LangGraph graph."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.seed_data = load_json(settings.seed_data_path)
        self.batch_calls = load_json(settings.simulated_calls_path)
        self.relational, self.documents = create_stores(settings)
        self.rag = KnowledgeBaseRAG(settings)
        self.graph = build_voice_agent_graph(settings, self.relational, rag=self.rag)
        self.history: list[dict[str, Any]] = []
        self.last_waitlist_outcomes: list[dict[str, Any]] = []
        self.pending_call: dict[str, Any] | None = None
        self.call_counter = 0
        self.reset()

    def close(self) -> None:
        self.relational.close()
        self.documents.close()

    def reset(self) -> dict[str, Any]:
        self.relational.init_schema()
        self.relational.seed(self.seed_data, self.settings.service_date, reset=True)
        self.documents.reset()
        self.history = []
        self.last_waitlist_outcomes = []
        self.pending_call = None
        self.call_counter = 0
        return self.snapshot()

    def _build_slot_matrix(self) -> list[dict[str, Any]]:
        techs = self.relational.list_technicians()
        visits = self.relational.list_visits(self.settings.service_date)
        final_rows = self.relational.get_final_schedule_by_technician(self.settings.service_date)

        final_map: dict[tuple[str, str], dict[str, Any]] = {}
        for row in final_rows:
            final_map[(row["technician_id"], row["time_slot"])] = row

        active_hold = {
            "scheduled",
            "confirmed",
            "wrong_key_retry",
            "no_answer_retry",
            "escalated_urgent",
            "human_handoff",
        }
        visit_map: dict[tuple[str, str], dict[str, Any]] = {}
        for v in visits:
            tech_id = v.get("assigned_technician_id")
            if tech_id and v["status"] in active_hold:
                visit_map[(tech_id, v["scheduled_slot"])] = v

        rows: list[dict[str, Any]] = []
        for slot in VALID_TIME_SLOTS:
            cells: list[dict[str, Any]] = []
            occupied = 0
            for t in techs:
                tid = t["technician_id"]
                fs = final_map.get((tid, slot))
                vis = visit_map.get((tid, slot))
                if fs:
                    occupied += 1
                    cells.append(
                        {
                            "technician_id": tid,
                            "technician_name": t["name"],
                            "state": fs["entry_type"],  # confirmed | waitlist_promoted
                            "ref": fs["booking_ref"],
                            "customer_name": fs["customer_name"],
                            "appliance_type": fs["appliance_type"],
                            "reason": fs["decision_reason"],
                        }
                    )
                elif vis:
                    occupied += 1
                    cells.append(
                        {
                            "technician_id": tid,
                            "technician_name": t["name"],
                            "state": vis["status"],
                            "ref": vis["visit_id"],
                            "customer_name": vis["customer_name"],
                            "appliance_type": vis["appliance_type"],
                            "reason": vis.get("notes") or "",
                        }
                    )
                else:
                    cells.append(
                        {
                            "technician_id": tid,
                            "technician_name": t["name"],
                            "state": "free",
                            "ref": None,
                            "customer_name": None,
                            "appliance_type": None,
                            "reason": f"Open for: {', '.join(t['skills'])}",
                        }
                    )
            rows.append(
                {
                    "time_slot": slot,
                    "occupied": occupied,
                    "capacity": len(techs),
                    "is_full": occupied >= len(techs),
                    "cells": cells,
                }
            )
        return rows

    def _dynamic_open_slot_replies(self) -> dict[str, list[dict[str, Any]]]:
        visits = self.relational.list_visits(self.settings.service_date)
        result: dict[str, list[dict[str, Any]]] = {}
        for v in visits:
            open_slots = self.relational.list_open_slots(
                self.settings.service_date,
                v["appliance_type"],
                exclude_visit_id=v["visit_id"],
            )
            seen: set[str] = set()
            options: list[dict[str, Any]] = []
            for item in open_slots:
                slot = item["time_slot"]
                if slot in seen:
                    continue
                seen.add(slot)
                words = _slot_label_words(slot)
                options.append(
                    {
                        "slot": slot,
                        "technician_name": item["technician_name"],
                        "technician_id": item["technician_id"],
                        "is_current": slot == v["scheduled_slot"],
                        "label": (
                            f"Keep {slot} ({item['technician_name']})"
                            if slot == v["scheduled_slot"]
                            else f"Move to open slot {slot} ({item['technician_name']})"
                        ),
                        "message": (
                            f"My {v['appliance_type']} needs checking near Indiranagar Metro. "
                            f"Please book {words}."
                        ),
                    }
                )
            result[v["visit_id"]] = options
        return result

    def _record_history_entry(
        self,
        *,
        final_state: dict[str, Any],
        node_steps: list[dict[str, Any]],
        error_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        call_id = final_state["call_id"]
        decision = final_state.get("decision_result") or {}
        mongo_doc = self.documents.get_sample_document(call_id)
        entry = {
            "call_id": call_id,
            "run_id": final_state.get("run_id"),
            "visit_id": final_state["visit_id"],
            "customer_id": final_state["customer_id"],
            "customer_name": final_state.get("customer_name"),
            "appliance_type": final_state.get("appliance_type"),
            "scheduled_slot": final_state.get("scheduled_slot"),
            "answered": bool(final_state.get("answered", False)),
            "dtmf_input": final_state.get("dtmf_input"),
            "customer_message": final_state.get("customer_message", ""),
            "call_outcome": final_state.get("call_outcome"),
            "decision_status": "error" if error_info else decision.get("decision_status"),
            "assigned_technician_id": decision.get("assigned_technician_id"),
            "assigned_slot": decision.get("assigned_slot"),
            "slot_freed": bool(decision.get("slot_freed", False)),
            "human_handoff": bool(final_state.get("human_handoff", False)),
            "handoff_priority": decision.get("handoff_priority"),
            "handoff_category": decision.get("handoff_category"),
            "decision_reason": error_info["message"] if error_info else decision.get("decision_reason"),
            "final_message": final_state.get("final_message", ""),
            "calling_result": final_state.get("calling_result"),
            "extracted_details": final_state.get("extracted_details"),
            "rag_result": final_state.get("rag_result"),
            "decision_result": final_state.get("decision_result"),
            "handoff_ticket": final_state.get("handoff_ticket"),
            "transcript": final_state.get("transcript") or [],
            "audit_events": final_state.get("audit_events") or [],
            "node_steps": node_steps,
            "mongo_docs": mongo_doc,
            "error": error_info,
            "created_at": _now_iso(),
        }
        self.history.insert(0, entry)
        return entry

    def _run_graph_with_trace(
        self,
        initial_state: dict[str, Any],
        *,
        tags: list[str] | None = None,
        emit: Callable[[dict[str, Any]], None] | None = None,
        delay_sec: float = 0.0,
        skip_calling_animation: bool = False,
        prior_transcript: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Stream the real compiled LangGraph StateGraph and persist results."""
        accumulated = copy.deepcopy(initial_state)
        node_steps: list[dict[str, Any]] = []
        config = {
            "run_name": f"voice-agent-ui:{initial_state['visit_id']}",
            "tags": tags or ["interactive-ui", initial_state["visit_id"]],
            "metadata": {
                "visit_id": initial_state["visit_id"],
                "customer_id": initial_state["customer_id"],
                "service_date": initial_state["service_date"],
                "call_id": initial_state["call_id"],
            },
        }
        error_info: dict[str, Any] | None = None

        if emit:
            emit({"type": "run_started", "call_id": initial_state["call_id"], "visit_id": initial_state["visit_id"]})

        try:
            for chunk in self.graph.stream(initial_state, config=config, stream_mode="updates"):
                for node_name, update in chunk.items():
                    if not isinstance(update, dict):
                        continue
                    t0 = time.perf_counter()
                    _merge_state_update(accumulated, update)
                    summary = _compact_node_summary(node_name, update)
                    step_payload = {
                        "node": node_name,
                        "summary": summary,
                        "update": update,
                        "timestamp": _now_iso(),
                        "cached": bool(skip_calling_animation and node_name == "calling_agent"),
                        "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
                    }
                    node_steps.append(step_payload)
                    if emit and not step_payload["cached"]:
                        emit({"type": "node_update", "step": step_payload})
                        if delay_sec > 0:
                            time.sleep(delay_sec)
        except Exception as exc:
            error_info = {
                "node": "detail_agent",
                "type": type(exc).__name__,
                "message": str(exc),
            }
            if emit:
                emit({"type": "node_error", "error": error_info})

        # Keep full multi-turn conversation intact without duplicating earlier turns.
        if prior_transcript:
            new_turns = accumulated.get("transcript") or []
            target_speakers = ("customer", "customer_dtmf")
            # If prior_transcript already contains the calling_agent prompt for this turn, start at the customer text.
            if any(t.get("speaker") == "customer_dtmf" for t in prior_transcript[-3:]):
                if any(t.get("speaker") == "customer" for t in new_turns):
                    target_speakers = ("customer",)
            start_idx = next(
                (i for i, t in enumerate(new_turns) if t.get("speaker") in target_speakers),
                0,
            )
            accumulated["transcript"] = [*prior_transcript, *new_turns[start_idx:]]

        if error_info is None:
            persist_run_to_databases(
                final_state=accumulated,
                relational=self.relational,
                documents=self.documents,
            )

        record = self._record_history_entry(
            final_state=accumulated,
            node_steps=node_steps,
            error_info=error_info,
        )
        return record

    def _next_call_id(self, visit_id: str) -> str:
        self.call_counter += 1
        return f"CALL-{visit_id}-{self.call_counter:02d}-{uuid.uuid4().hex[:4].upper()}"

    def start_call(self, visit_id: str, emit: Callable[[dict[str, Any]], None] | None = None, delay_sec: float = 0.0) -> dict[str, Any]:
        visit = self.relational.get_visit(visit_id)
        if not visit:
            raise ValueError(f"Unknown visit_id: {visit_id}")

        self.pending_call = None
        if visit.get("do_not_call"):
            initial = _build_initial_state(
                visit=visit,
                answered=False,
                dtmf_input=None,
                customer_message="",
                call_id=self._next_call_id(visit_id),
            )
            record = self._run_graph_with_trace(
                initial,
                tags=["interactive-ui", "dnd-suppressed", visit_id],
                emit=emit,
                delay_sec=delay_sec,
            )
            return {"phase": "completed", "dnd_suppressed": True, "record": record, "state": self.snapshot()}

        call_id = self._next_call_id(visit_id)
        self.pending_call = {
            "phase": "ringing",
            "call_id": call_id,
            "base_call_id": call_id,
            "attempt_number": 1,
            "max_dtmf_retries": self.settings.max_dtmf_retries,
            "visit": visit,
            "greeting": f"Hello {visit['customer_name']}, {STANDARD_GREETING}",
            "calling_step": None,
            "dtmf_input": None,
            "answered": None,
            "transcript": [],
        }
        return {"phase": "ringing", "pending_call": copy.deepcopy(self.pending_call), "state": self.snapshot()}

    def submit_dtmf(
        self,
        *,
        visit_id: str,
        answered: bool,
        dtmf_input: str | None,
        early_message: str = "",
        emit: Callable[[dict[str, Any]], None] | None = None,
        delay_sec: float = 0.0,
    ) -> dict[str, Any]:
        visit = self.relational.get_visit(visit_id)
        if not visit:
            raise ValueError(f"Unknown visit_id: {visit_id}")

        same_pending = bool(self.pending_call and self.pending_call["visit"]["visit_id"] == visit_id)
        base_call_id = (
            self.pending_call.get("base_call_id") or self.pending_call["call_id"]
            if same_pending
            else self._next_call_id(visit_id)
        )
        attempt_number = int(self.pending_call.get("attempt_number", 1)) if same_pending else 1
        max_retries = int(self.settings.max_dtmf_retries)
        prior_transcript = (
            list(self.pending_call.get("transcript") or [])
            if same_pending and self.pending_call.get("phase") == "dtmf_retry"
            else None
        )
        # Save each DTMF attempt under a unique call_id so every wrong_key AND recovery press is persisted.
        attempt_call_id = f"{base_call_id}-A{attempt_number}" if (same_pending and attempt_number > 1) else base_call_id

        clean_dtmf = str(dtmf_input).strip() if dtmf_input is not None and str(dtmf_input).strip() != "" else None
        initial = _build_initial_state(
            visit=visit,
            answered=bool(answered),
            dtmf_input=clean_dtmf,
            customer_message=early_message,
            call_id=attempt_call_id,
            attempt_number=attempt_number,
            max_dtmf_retries=max_retries,
        )

        # Peek via the real calling_agent function to decide whether to pause for Step B.
        calling_update = run_calling_agent(initial)
        if calling_update.get("route_next") == "detail_agent":
            summary = _compact_node_summary("calling_agent", calling_update)
            calling_step = {
                "node": "calling_agent",
                "summary": summary,
                "update": calling_update,
                "timestamp": _now_iso(),
                "cached": False,
                "duration_ms": 0.4,
            }
            if emit:
                emit({"type": "run_started", "call_id": attempt_call_id, "visit_id": visit_id})
                emit({"type": "node_update", "step": calling_step})
                if delay_sec > 0:
                    time.sleep(min(delay_sec, 0.5))
            new_turns = calling_update.get("transcript") or []
            if prior_transcript:
                start_idx = next(
                    (i for i, t in enumerate(new_turns) if t.get("speaker") in ("customer", "customer_dtmf")),
                    0,
                )
                merged_transcript = [*prior_transcript, *new_turns[start_idx:]]
            else:
                merged_transcript = new_turns
            self.pending_call = {
                "phase": "awaiting_reply",
                "call_id": attempt_call_id,
                "base_call_id": base_call_id,
                "attempt_number": attempt_number,
                "max_dtmf_retries": max_retries,
                "visit": visit,
                "greeting": f"Hello {visit['customer_name']}, {STANDARD_GREETING}",
                "calling_step": calling_step,
                "dtmf_input": clean_dtmf,
                "answered": True,
                "agent_prompt": calling_update.get("final_message", ""),
                "call_outcome": calling_update.get("call_outcome", ""),
                "transcript": merged_transcript,
            }
            return {
                "phase": "awaiting_reply",
                "pending_call": copy.deepcopy(self.pending_call),
                "step": calling_step,
                "state": self.snapshot(),
            }

        # Terminal OR retryable wrong_key: always execute the full graph & persist this response!
        self.pending_call = None
        record = self._run_graph_with_trace(
            initial,
            tags=["interactive-ui", calling_update.get("call_outcome", "terminal"), visit_id],
            emit=emit,
            delay_sec=delay_sec,
            prior_transcript=prior_transcript,
        )

        # Keep IVR buttons open when an invalid key is pressed and retries remain!
        if calling_update.get("call_outcome") == "wrong_key" and attempt_number < max_retries:
            visit_after = self.relational.get_visit(visit_id) or visit
            self.pending_call = {
                "phase": "dtmf_retry",
                "call_id": attempt_call_id,
                "base_call_id": base_call_id,
                "attempt_number": attempt_number + 1,
                "max_dtmf_retries": max_retries,
                "last_invalid_key": clean_dtmf or "<empty>",
                "visit": visit_after,
                "greeting": f"Hello {visit['customer_name']}, {STANDARD_GREETING}",
                "transcript": record.get("transcript") or [],
            }
            return {
                "phase": "dtmf_retry",
                "pending_call": copy.deepcopy(self.pending_call),
                "record": record,
                "state": self.snapshot(),
            }

        return {"phase": "completed", "record": record, "state": self.snapshot()}

    def _maybe_continue_call(self, visit: dict[str, Any], record: dict[str, Any], dtmf: str | None, calling_step: dict[str, Any] | None) -> str:
        """Keep the phone call interactive when details are missing or open alternative slots exist."""
        if record.get("error"):
            self.pending_call = None
            return "completed"

        decision = record.get("decision_result") or {}
        status = record.get("decision_status")
        cat = decision.get("handoff_category")
        alts = decision.get("alternative_slots") or []

        if status == "needs_details":
            self.pending_call = {
                "phase": "needs_details",
                "call_id": record["call_id"],
                "attempt_number": int(self.pending_call.get("attempt_number", 1)) if self.pending_call else 1,
                "visit": visit,
                "calling_step": calling_step,
                "dtmf_input": dtmf or "1",
                "answered": True,
                "previous_extracted": record.get("extracted_details"),
                "expected_fields": decision.get("missing_fields") or [],
                "alternative_slots": alts,
                "transcript": record.get("transcript") or [],
                "agent_prompt": record.get("final_message", ""),
            }
            return "needs_details"

        if status == "human_handoff" and cat in ("slot_full", "ambiguous_slot", "slot_conflict_race") and alts:
            self.pending_call = {
                "phase": "offering_alternatives",
                "call_id": record["call_id"],
                "visit": visit,
                "calling_step": calling_step,
                "dtmf_input": "3",
                "answered": True,
                "previous_extracted": record.get("extracted_details"),
                "expected_fields": ["preferred_slot"],
                "alternative_slots": alts,
                "transcript": record.get("transcript") or [],
                "agent_prompt": record.get("final_message", ""),
                "handoff_category": cat,
            }
            return "offering_alternatives"

        self.pending_call = None
        return "completed"

    def submit_reply(
        self,
        *,
        visit_id: str | None,
        dtmf_input: str | None,
        customer_message: str,
        inject_failure: str | None = None,
        emit: Callable[[dict[str, Any]], None] | None = None,
        delay_sec: float = 0.0,
    ) -> dict[str, Any]:
        prior_extracted: dict[str, Any] | None = None
        expected_fields: list[str] = []
        prior_transcript: list[dict[str, Any]] | None = None
        calling_step: dict[str, Any] | None = None
        attempt_number = 1

        if self.pending_call and (not visit_id or self.pending_call["visit"]["visit_id"] == visit_id):
            vid = self.pending_call["visit"]["visit_id"]
            call_id = self.pending_call["call_id"]
            dtmf = self.pending_call["dtmf_input"] or "1"
            attempt_number = int(self.pending_call.get("attempt_number", 1))
            skip_calling = self.pending_call["phase"] in ("awaiting_reply", "needs_details", "offering_alternatives")
            prior_extracted = self.pending_call.get("previous_extracted")
            expected_fields = self.pending_call.get("expected_fields") or []
            calling_step = self.pending_call.get("calling_step")
            if self.pending_call["phase"] in ("awaiting_reply", "needs_details", "offering_alternatives") and self.pending_call.get("transcript"):
                prior_transcript = self.pending_call.get("transcript") or []
        else:
            if not visit_id:
                raise ValueError("No active call and no visit_id provided.")
            vid = visit_id
            call_id = self._next_call_id(vid)
            dtmf = str(dtmf_input).strip() if dtmf_input is not None else "1"
            skip_calling = False

        visit = self.relational.get_visit(vid)
        if not visit:
            raise ValueError(f"Unknown visit_id: {vid}")

        self.pending_call = None
        initial = _build_initial_state(
            visit=visit,
            answered=True,
            dtmf_input=dtmf,
            customer_message=(customer_message or "").strip(),
            call_id=call_id,
            attempt_number=attempt_number,
            max_dtmf_retries=self.settings.max_dtmf_retries,
            inject_failure=inject_failure or None,
            previous_extracted=prior_extracted,
            expected_fields=expected_fields,
            require_complete_details=True,
        )
        record = self._run_graph_with_trace(
            initial,
            tags=["interactive-ui", vid],
            emit=emit,
            delay_sec=delay_sec,
            skip_calling_animation=skip_calling,
            prior_transcript=prior_transcript,
        )
        # Refresh visit row in case slot/status changed.
        visit_after = self.relational.get_visit(vid) or visit
        step_ref = calling_step or next((s for s in record["node_steps"] if s["node"] == "calling_agent"), None)
        next_phase = self._maybe_continue_call(visit_after, record, dtmf, step_ref)
        return {
            "phase": next_phase,
            "pending_call": copy.deepcopy(self.pending_call),
            "record": record,
            "state": self.snapshot(),
        }

    def cancel_pending(self) -> dict[str, Any]:
        self.pending_call = None
        return {"phase": "idle", "state": self.snapshot()}

    def run_waitlist_fill(self) -> dict[str, Any]:
        outcomes = fill_waitlist_slots(self.relational, self.settings.service_date)
        self.last_waitlist_outcomes = outcomes
        return {"outcomes": outcomes, "state": self.snapshot()}

    def run_preset(
        self,
        *,
        case_number: int,
        use_fresh_snapshot: bool = True,
        emit: Callable[[dict[str, Any]], None] | None = None,
        delay_sec: float = 0.0,
    ) -> dict[str, Any]:
        tc = next((c for c in REQUIRED_TEST_CASES if c["case_number"] == case_number), None)
        if not tc:
            raise ValueError(f"Unknown test case number: {case_number}")
        if use_fresh_snapshot:
            self.reset()
        visit = self.relational.get_visit(tc["visit_id"])
        if not visit:
            raise ValueError(f"Unknown visit_id: {tc['visit_id']}")
        self.pending_call = None
        initial = _build_initial_state(
            visit=visit,
            answered=bool(tc["answered"]),
            dtmf_input=tc["dtmf_input"],
            customer_message=tc["customer_message"],
            run_id=f"tc-{case_number}",
            call_id=self._next_call_id(tc["visit_id"]),
            attempt_number=1,
            max_dtmf_retries=self.settings.max_dtmf_retries,
        )
        record = self._run_graph_with_trace(
            initial,
            tags=["required-test-case", f"case-{case_number}"],
            emit=emit,
            delay_sec=delay_sec,
        )
        visit_after = self.relational.get_visit(tc["visit_id"]) or visit
        # Case 1 (invalid key) saves attempt 1 AND keeps IVR buttons open for retry.
        if record.get("call_outcome") == "wrong_key" and self.settings.max_dtmf_retries > 1:
            self.pending_call = {
                "phase": "dtmf_retry",
                "call_id": record["call_id"],
                "base_call_id": record["call_id"],
                "attempt_number": 2,
                "max_dtmf_retries": self.settings.max_dtmf_retries,
                "last_invalid_key": tc["dtmf_input"] or "<empty>",
                "visit": visit_after,
                "greeting": f"Hello {visit['customer_name']}, {STANDARD_GREETING}",
                "transcript": record.get("transcript") or [],
            }
            return {
                "phase": "dtmf_retry",
                "pending_call": copy.deepcopy(self.pending_call),
                "case": tc,
                "record": record,
                "state": self.snapshot(),
            }
        step_ref = next((s for s in record["node_steps"] if s["node"] == "calling_agent"), None)
        next_phase = self._maybe_continue_call(visit_after, record, tc["dtmf_input"], step_ref)
        return {
            "phase": next_phase,
            "pending_call": copy.deepcopy(self.pending_call),
            "case": tc,
            "record": record,
            "state": self.snapshot(),
        }

    def run_batch(
        self,
        *,
        emit: Callable[[dict[str, Any]], None] | None = None,
        delay_sec: float = 0.0,
    ) -> dict[str, Any]:
        self.reset()
        batch_records: list[dict[str, Any]] = []
        run_id = f"batch-{uuid.uuid4().hex[:8]}"
        for idx, item in enumerate(self.batch_calls, start=1):
            visit = self.relational.get_visit(item["visit_id"])
            if not visit:
                continue
            initial = _build_initial_state(
                visit=visit,
                answered=bool(item["answered"]),
                dtmf_input=item["dtmf_input"],
                customer_message=item["customer_message"],
                run_id=run_id,
                call_id=f"CALL-{item['visit_id']}-{idx:02d}",
            )
            record = self._run_graph_with_trace(
                initial,
                tags=["batch-simulation", item["visit_id"]],
                emit=emit,
                delay_sec=delay_sec,
            )
            batch_records.append(record)
            if emit:
                emit({"type": "batch_progress", "done": idx, "total": len(self.batch_calls), "record": record})

        waitlist_outcomes = fill_waitlist_slots(self.relational, self.settings.service_date)
        self.last_waitlist_outcomes = waitlist_outcomes
        if emit:
            emit({"type": "waitlist_done", "outcomes": waitlist_outcomes})
        return {
            "phase": "batch_completed",
            "records_count": len(batch_records),
            "waitlist_outcomes": waitlist_outcomes,
            "state": self.snapshot(),
        }

    def snapshot(self) -> dict[str, Any]:
        visits = self.relational.list_visits(self.settings.service_date)
        techs = self.relational.list_technicians()
        waitlist = self.relational.list_waiting_list(self.settings.service_date)
        final_schedule = self.relational.get_final_schedule_by_technician(self.settings.service_date)
        handoffs = self.documents.find_human_handoffs()
        tech_names = {t["technician_id"]: t["name"] for t in techs}
        for v in visits:
            v["assigned_technician_name"] = tech_names.get(v.get("assigned_technician_id") or "")

        confirmed_count = sum(1 for r in final_schedule if r["entry_type"] == "confirmed")
        promoted_count = sum(1 for r in final_schedule if r["entry_type"] == "waitlist_promoted")
        dnd_count = sum(1 for v in visits if v.get("do_not_call"))

        presets = [
            {
                **tc,
                "summary": TEST_CASE_SUMMARIES.get(tc["case_number"], ""),
            }
            for tc in REQUIRED_TEST_CASES
        ]

        return {
            "config": {
                "llm_provider": self.settings.llm_provider,
                "db_backend": self.settings.db_backend,
                "service_date": self.settings.service_date,
                "rag_min_score": self.settings.rag_min_score,
                "standard_greeting": STANDARD_GREETING,
            },
            "metrics": {
                "total_visits": len(visits),
                "calls_run": len(self.history),
                "confirmed": confirmed_count,
                "waitlist_promoted": promoted_count,
                "final_schedule_total": len(final_schedule),
                "human_handoffs": len(handoffs),
                "dnd_customers": dnd_count,
                "double_bookings": len(final_schedule) - len({(r["technician_id"], r["time_slot"]) for r in final_schedule}),
            },
            "visits": visits,
            "technicians": techs,
            "slot_matrix": self._build_slot_matrix(),
            "waiting_list": waitlist,
            "last_waitlist_outcomes": self.last_waitlist_outcomes,
            "final_schedule": final_schedule,
            "human_handoffs": handoffs,
            "history": self.history[:40],
            "pending_call": copy.deepcopy(self.pending_call),
            "node_descriptions": NODE_DESCRIPTIONS,
            "presets": presets,
            "predecided_replies": PREDECIDED_REPLIES,
            "quick_landmarks": QUICK_LANDMARKS,
            "quick_problems_by_appliance": QUICK_PROBLEMS_BY_APPLIANCE,
            "open_slot_replies_by_visit": self._dynamic_open_slot_replies(),
        }


class VoiceAgentUIServer:
    """HTTP server binding InteractiveSession to the dual-UI frontend."""

    def __init__(self, settings: Settings, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.settings = settings
        self.host = host
        self.port = port
        self.executor = _SingleThreadExecutor()
        self.session: InteractiveSession = self.executor.run(lambda: InteractiveSession(settings))
        self.httpd = ThreadingHTTPServer((host, port), self._make_handler())
        self.httpd.daemon_threads = True
        self.actual_port = int(self.httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.actual_port}"

    def serve_forever(self) -> None:
        try:
            self.httpd.serve_forever()
        finally:
            self.shutdown()

    def start_background(self) -> threading.Thread:
        thread = threading.Thread(target=self.httpd.serve_forever, name="voice-agent-http", daemon=True)
        thread.start()
        return thread

    def shutdown(self) -> None:
        try:
            self.httpd.shutdown()
        except Exception:
            pass
        try:
            self.httpd.server_close()
        except Exception:
            pass
        try:
            self.executor.run(self.session.close)
        except Exception:
            pass
        self.executor.stop()

    def _make_handler(self):
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                # Keep terminal clean unless debugging errors.
                return

            def _send_json(self, payload: Any, status: int = 200) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _read_json_body(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or "0")
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                return json.loads(raw.decode("utf-8"))

            def _parse_delay(self, body: dict[str, Any]) -> float:
                speed = str(body.get("speed") or "normal").lower()
                ms = SPEED_DELAY_MS.get(speed, SPEED_DELAY_MS["normal"])
                return ms / 1000.0

            def _stream_ndjson(self, fn: Callable[[Callable[[dict[str, Any]], None]], dict[str, Any]]) -> None:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True

                write_lock = threading.Lock()
                broken = False

                def emit(event: dict[str, Any]) -> None:
                    nonlocal broken
                    if broken:
                        return
                    line = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
                    with write_lock:
                        try:
                            self.wfile.write(line)
                            self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError, OSError):
                            broken = True

                try:
                    result = server_ref.executor.run(lambda: fn(emit))
                    emit({"type": "done", "result": result})
                except Exception as exc:
                    emit({"type": "server_error", "error": str(exc)})

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path

                if path in ALLOWED_STATIC_FILES:
                    filename, content_type = ALLOWED_STATIC_FILES[path]
                    target = UI_STATIC_DIR / filename
                    if not target.is_file():
                        self._send_json({"error": f"Missing UI file: {target.name}"}, status=404)
                        return
                    body = target.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", f"{content_type}; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if path == "/api/state":
                    try:
                        snap = server_ref.executor.run(server_ref.session.snapshot)
                        self._send_json(snap)
                    except Exception as exc:
                        self._send_json({"error": str(exc)}, status=500)
                    return

                if path == "/api/health":
                    self._send_json({"ok": True})
                    return

                self._send_json({"error": f"Not found: {path}"}, status=404)

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path
                try:
                    body = self._read_json_body()
                except Exception as exc:
                    self._send_json({"error": f"Invalid JSON body: {exc}"}, status=400)
                    return

                delay_sec = self._parse_delay(body)

                if path == "/api/call/start":
                    visit_id = str(body.get("visit_id") or "")
                    self._stream_ndjson(
                        lambda emit: server_ref.session.start_call(visit_id, emit=emit, delay_sec=delay_sec)
                    )
                    return

                if path == "/api/call/dtmf":
                    visit_id = str(body.get("visit_id") or "")
                    answered = bool(body.get("answered", True))
                    dtmf_input = body.get("dtmf_input")
                    early_message = str(body.get("early_message") or "")
                    self._stream_ndjson(
                        lambda emit: server_ref.session.submit_dtmf(
                            visit_id=visit_id,
                            answered=answered,
                            dtmf_input=dtmf_input,
                            early_message=early_message,
                            emit=emit,
                            delay_sec=delay_sec,
                        )
                    )
                    return

                if path == "/api/call/reply":
                    visit_id = body.get("visit_id")
                    dtmf_input = body.get("dtmf_input")
                    message = str(body.get("customer_message") or "")
                    inject_failure = body.get("inject_failure")
                    self._stream_ndjson(
                        lambda emit: server_ref.session.submit_reply(
                            visit_id=str(visit_id) if visit_id else None,
                            dtmf_input=str(dtmf_input) if dtmf_input is not None else None,
                            customer_message=message,
                            inject_failure=str(inject_failure) if inject_failure else None,
                            emit=emit,
                            delay_sec=delay_sec,
                        )
                    )
                    return

                if path == "/api/call/cancel":
                    try:
                        res = server_ref.executor.run(server_ref.session.cancel_pending)
                        self._send_json(res)
                    except Exception as exc:
                        self._send_json({"error": str(exc)}, status=500)
                    return

                if path == "/api/preset/run":
                    try:
                        case_number = int(body.get("case_number"))
                    except Exception:
                        self._send_json({"error": "case_number must be an integer 1..8"}, status=400)
                        return
                    use_fresh = bool(body.get("use_fresh_snapshot", True))
                    self._stream_ndjson(
                        lambda emit: server_ref.session.run_preset(
                            case_number=case_number,
                            use_fresh_snapshot=use_fresh,
                            emit=emit,
                            delay_sec=delay_sec,
                        )
                    )
                    return

                if path == "/api/waitlist/fill":
                    try:
                        res = server_ref.executor.run(server_ref.session.run_waitlist_fill)
                        self._send_json(res)
                    except Exception as exc:
                        self._send_json({"error": str(exc)}, status=500)
                    return

                if path == "/api/batch/run":
                    batch_delay = min(delay_sec, 0.28)
                    self._stream_ndjson(
                        lambda emit: server_ref.session.run_batch(emit=emit, delay_sec=batch_delay)
                    )
                    return

                if path == "/api/reset":
                    try:
                        snap = server_ref.executor.run(server_ref.session.reset)
                        self._send_json({"ok": True, "state": snap})
                    except Exception as exc:
                        self._send_json({"error": str(exc)}, status=500)
                    return

                self._send_json({"error": f"Not found: {path}"}, status=404)

        return Handler
