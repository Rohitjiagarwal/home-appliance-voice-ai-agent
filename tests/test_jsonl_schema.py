"""Validate that all 10 fine-tuning JSONL samples conform strictly to ExtractedDetails."""

from __future__ import annotations

import json
from pathlib import Path

from voice_agent.schemas import ExtractedDetails

JSONL_PATH = Path(__file__).resolve().parents[1] / "data" / "fine_tuning" / "detail_extraction_samples.jsonl"


def test_jsonl_has_ten_valid_bilingual_samples() -> None:
    lines = [ln.strip() for ln in JSONL_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 10

    languages_seen: set[str] = set()
    for idx, raw_line in enumerate(lines, start=1):
        record = json.loads(raw_line)
        assert "messages" in record, f"Line {idx} missing 'messages'"
        roles = [m["role"] for m in record["messages"]]
        assert roles == ["system", "user", "assistant"], f"Line {idx} unexpected roles: {roles}"
        assistant_json = json.loads(record["messages"][2]["content"])
        parsed = ExtractedDetails.model_validate(assistant_json)
        languages_seen.add(parsed.language)

    assert {"en", "hi", "hinglish"}.issubset(languages_seen)
