"""Run all 8 required assignment test cases and export outputs/test_case_results.{json,md}."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice_agent.config import get_settings
from voice_agent.runner import run_all_test_cases


def _write_markdown(results: list[dict], service_date: str, llm_provider: str, out_path: Path) -> None:
    lines: list[str] = [
        "# Test Case Results (All 8 Required Scenarios)",
        "",
        f"- **Service Date:** `{service_date}`",
        f"- **LLM Provider:** `{llm_provider}`",
        "",
        "| Case | Scenario | Call Outcome | Decision | Human Handoff | Priority | One-Line Reason |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['case_number']} | {r['title']} | `{r['call_outcome']}` | "
            f"`{r['decision_status']}` | {'Yes' if r['human_handoff'] else 'No'} | "
            f"`{r['handoff_priority'] or '—'}` | {r['decision_reason']} |"
        )

    lines += ["", "---", "", "## Detailed Outputs"]
    for r in results:
        lines += [
            "",
            f"### Case {r['case_number']}: {r['title']}",
            f"- **Visit ID:** `{r['visit_id']}`",
            f"- **Input:** `answered={r['input']['answered']}`, `dtmf={r['input']['dtmf_input']}`, `message={r['input']['customer_message']!r}`",
            f"- **DB Visit Status After:** `{r['db_visit_status']}` | **Customer DND After:** `{r['customer_dnd_after']}` | **Slot Freed:** `{r['slot_freed']}`",
            f"- **Decision Reason:** {r['decision_reason']}",
            f"- **Agent Reply:** {r['agent_reply']}",
        ]
        if r.get("alternative_slots"):
            alts = ", ".join(f"{a['time_slot']} ({a['technician_name']})" for a in r["alternative_slots"])
            lines.append(f"- **Alternative Open Slots:** {alts}")
        if r.get("rag_result"):
            rag = r["rag_result"]
            lines.append(
                f"- **RAG Lookup:** `answered={rag['answered']}`, `top_score={rag['top_score']}`, "
                f"`escalate_to_human={rag['escalate_to_human']}`, `sources={rag['sources']}`"
            )
        if r.get("extracted_details"):
            lines.append("```json")
            lines.append(json.dumps(r["extracted_details"], indent=2, ensure_ascii=False))
            lines.append("```")

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    settings = get_settings()
    settings.outputs_dir.mkdir(parents=True, exist_ok=True)
    results = run_all_test_cases(settings)

    (settings.outputs_dir / "test_case_results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    _write_markdown(
        results,
        service_date=settings.service_date,
        llm_provider=settings.llm_provider,
        out_path=settings.outputs_dir / "test_case_results.md",
    )
    print(f"Executed {len(results)}/8 required test cases:")
    for r in results:
        print(
            f"  Case {r['case_number']}: [{r['decision_status']}] "
            f"handoff={r['human_handoff']} ({r['handoff_priority'] or '-'}) — {r['decision_reason']}"
        )
    print(f"Saved: {settings.outputs_dir / 'test_case_results.md'}")


if __name__ == "__main__":
    main()
