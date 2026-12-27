"""Run the full 10-visit + 4-waitlist simulation and write outputs/batch_schedule.{json,md}."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice_agent.config import get_settings
from voice_agent.runner import run_batch_simulation


def _write_markdown(report: dict, out_path: Path) -> None:
    lines: list[str] = [
        f"# Tomorrow's Simulation Report ({report['service_date']})",
        "",
        f"- **DB Backend:** `{report['db_backend']}`",
        f"- **LLM Provider:** `{report['llm_provider']}`",
        f"- **Run ID:** `{report['run_id']}`",
        "",
        "## 1. Call Outcomes (10 Booked Visits)",
        "",
        "| Visit | Customer | Appliance | Initial Slot | DTMF | Decision | Tech / Slot | Human? | One-Line Reason |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["call_results"]:
        tech_slot = (
            f"{r['assigned_technician_id']} / {r['assigned_slot']}"
            if r.get("assigned_technician_id") and r.get("assigned_slot")
            else "—"
        )
        dtmf = r["dtmf_input"] if r["answered"] else "no_answer"
        human = f"Yes ({r['handoff_priority']})" if r["human_handoff"] else "No"
        lines.append(
            f"| {r['visit_id']} | {r['customer_name']} | {r['appliance_type']} | "
            f"{r['initial_slot']} | `{dtmf}` | `{r['decision_status']}` | {tech_slot} | "
            f"{human} | {r['decision_reason']} |"
        )

    lines += [
        "",
        "## 2. Waiting List Outcomes (4 Customers)",
        "",
        "| Waitlist | Customer | Appliance | Status | Assigned Tech / Slot | One-Line Reason |",
        "|---|---|---|---|---|---|",
    ]
    for w in report["waitlist_outcomes"]:
        assigned = (
            f"{w['assigned_technician_id']} / {w['assigned_slot']}"
            if w.get("assigned_technician_id")
            else "—"
        )
        lines.append(
            f"| {w['waitlist_id']} | {w.get('customer_name', '')} | {w.get('appliance_type', '')} | "
            f"`{w['status']}` | {assigned} | {w['reason']} |"
        )

    lines += [
        "",
        "## 3. Final Schedule by Technician (Zero Double Bookings)",
        "",
        "| Technician | Zone | Slot | Type | Ref | Customer | Appliance | Reason |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in report["final_schedule_by_technician"]:
        lines.append(
            f"| {s['technician_id']} ({s['technician_name']}) | {s['zone']} | "
            f"`{s['time_slot']}` | `{s['entry_type']}` | {s['booking_ref']} | "
            f"{s['customer_name']} | {s['appliance_type']} | {s['decision_reason']} |"
        )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    settings = get_settings()
    settings.outputs_dir.mkdir(parents=True, exist_ok=True)
    report = run_batch_simulation(settings)

    (settings.outputs_dir / "batch_schedule.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    _write_markdown(report, settings.outputs_dir / "batch_schedule.md")

    if report.get("mongo_sample_document"):
        sample_json = json.dumps(report["mongo_sample_document"], indent=2, ensure_ascii=False)
        (settings.outputs_dir / "mongo_sample_document.json").write_text(sample_json, encoding="utf-8")
        (ROOT / "db" / "mongo" / "sample_document.json").write_text(sample_json, encoding="utf-8")

    (settings.outputs_dir / "mongo_human_handoffs.json").write_text(
        json.dumps(report["mongo_human_handoffs"], indent=2, ensure_ascii=False), encoding="utf-8"
    )

    print(f"Batch simulation complete for {report['service_date']} (backend={report['db_backend']}, llm={report['llm_provider']})")
    print(f"  Final confirmed/promoted bookings : {len(report['final_schedule_by_technician'])}")
    print(f"  Waitlist promoted                 : {sum(1 for w in report['waitlist_outcomes'] if w['status'] == 'promoted')}/{len(report['waitlist_outcomes'])}")
    print(f"  Human handoff tickets (MongoDB)   : {len(report['mongo_human_handoffs'])}")
    print(f"Saved: {settings.outputs_dir / 'batch_schedule.md'}")


if __name__ == "__main__":
    main()
