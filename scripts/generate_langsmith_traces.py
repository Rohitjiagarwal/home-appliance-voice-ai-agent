"""Run and export 1 successful trace and 1 failed trace for LangSmith.

If LANGSMITH_API_KEY and LANGCHAIN_TRACING_V2=true (or LANGSMITH_TRACING=true) are set
in .env, this sends BOTH traces directly to LangSmith and prints the real project URL.
Regardless of key presence, it saves structured local trace JSON files under outputs/traces/.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice_agent.config import get_settings
from voice_agent.db import create_stores
from voice_agent.graph import build_voice_agent_graph
from voice_agent.rag import KnowledgeBaseRAG
from voice_agent.runner import load_json, run_single_interaction


def main() -> None:
    settings = get_settings()
    traces_dir = settings.outputs_dir / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)

    has_key = bool(os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY"))
    tracing_on = (
        os.getenv("LANGSMITH_TRACING", "").lower() == "true"
        or os.getenv("LANGCHAIN_TRACING_V2", "").lower() == "true"
    )
    if has_key and tracing_on:
        print(f"LangSmith LIVE tracing ENABLED -> project={settings.langsmith_project!r}")
    else:
        print(
            "LangSmith live upload NOT active (set LANGSMITH_API_KEY and "
            "LANGCHAIN_TRACING_V2=true in .env to publish live shareable trace URLs). "
            "Exporting structured local trace JSONs to outputs/traces/."
        )

    seed_data = load_json(settings.seed_data_path)
    rag = KnowledgeBaseRAG(settings)

    # ------------------------------------------------------------------
    # Trace 1: SUCCESSFUL RUN (Confirm + Hindi/English detail + RAG FAQ)
    # ------------------------------------------------------------------
    rel1, doc1 = create_stores(settings)
    rel1.init_schema()
    rel1.seed(seed_data, settings.service_date, reset=True)
    doc1.reset()
    graph1 = build_voice_agent_graph(settings, rel1, rag=rag)
    try:
        success_state = run_single_interaction(
            graph=graph1,
            relational=rel1,
            documents=doc1,
            visit_id="VIS-001",
            answered=True,
            dtmf_input="1",
            customer_message=(
                "Yes confirmed. My AC is not cooling and water is dripping inside. "
                "Landmark: opposite Jayanagar BDA Complex. 9 to 11 AM works well. "
                "Also, is there a warranty on repairs?"
            ),
            run_id="trace-success-001",
            call_id="CALL-TRACE-SUCCESS-01",
            tags=["langsmith-demo", "status:success", "rag-hit"],
        )
        success_payload = {
            "trace_type": "success",
            "status": "completed",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "langsmith_project": settings.langsmith_project,
            "live_uploaded": bool(has_key and tracing_on),
            "run_id": success_state["run_id"],
            "visit_id": success_state["visit_id"],
            "call_outcome": success_state.get("call_outcome"),
            "extracted_details": success_state.get("extracted_details"),
            "rag_result": success_state.get("rag_result"),
            "decision_result": success_state.get("decision_result"),
            "audit_events": success_state.get("audit_events"),
            "transcript": success_state.get("transcript"),
        }
        (traces_dir / "successful_trace.json").write_text(
            json.dumps(success_payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print("[OK] Successful trace completed: trace-success-001 (VIS-001 confirmed + RAG warranty answered)")
    finally:
        rel1.close()
        doc1.close()

    # ------------------------------------------------------------------
    # Trace 2: FAILED RUN (Intentional LLM 504 Timeout in detail_agent)
    # ------------------------------------------------------------------
    rel2, doc2 = create_stores(settings)
    rel2.init_schema()
    rel2.seed(seed_data, settings.service_date, reset=True)
    doc2.reset()
    graph2 = build_voice_agent_graph(settings, rel2, rag=rag)
    try:
        try:
            run_single_interaction(
                graph=graph2,
                relational=rel2,
                documents=doc2,
                visit_id="VIS-005",
                answered=True,
                dtmf_input="1",
                customer_message="AC cooling bilkul nahi kar raha hai, 11 se 1 baje aa jaiye.",
                run_id="trace-failed-001",
                call_id="CALL-TRACE-FAILED-01",
                tags=["langsmith-demo", "status:failed", "injected-timeout"],
                inject_failure="detail_llm_timeout",
            )
        except RuntimeError as exc:
            failed_payload = {
                "trace_type": "failed",
                "status": "error",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "langsmith_project": settings.langsmith_project,
                "live_uploaded": bool(has_key and tracing_on),
                "run_id": "trace-failed-001",
                "visit_id": "VIS-005",
                "failed_node": "detail_agent",
                "error_type": type(exc).__name__,
                "error_message": str(exc),
                "mitigation_in_production": (
                    "Retry with exponential backoff (2 attempts) -> fallback to secondary LLM provider -> "
                    "if still failing, route visit to human_handoff queue without dropping the call response."
                ),
                "traceback": traceback.format_exc(),
            }
            (traces_dir / "failed_trace.json").write_text(
                json.dumps(failed_payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            print(f"[EXPECTED FAILURE CAPTURED] Failed trace recorded: {type(exc).__name__}: {exc}")
    finally:
        rel2.close()
        doc2.close()

    if has_key and tracing_on:
        print(
            f"\nOpen LangSmith UI -> Projects -> '{settings.langsmith_project}' -> filter by tag "
            "'langsmith-demo' to copy the two shareable trace URLs (status:success & status:failed)."
        )


if __name__ == "__main__":
    main()
