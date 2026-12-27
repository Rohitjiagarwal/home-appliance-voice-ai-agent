"""Task 2: Detail Agent — extracts Hindi/Hinglish/English free text into structured JSON."""

from __future__ import annotations

import re
from typing import Any

from langchain_core.prompts import ChatPromptTemplate

from voice_agent.agents.calling_agent import contains_dnd_request
from voice_agent.config import Settings
from voice_agent.llm import build_chat_model, invoke_structured
from voice_agent.schemas import ExtractedDetails, VoiceAgentState

DETAIL_EXTRACTION_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You extract home appliance repair visit details from English, Hindi, or Hinglish text.\n"
            "Rules:\n"
            "- Only populate preferred_slot with one of: '09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00'.\n"
            "- If the time is vague/tentative (e.g. 'sometime after lunch, maybe'), set preferred_slot=null and slot_ambiguous=true.\n"
            "- If the customer says they will not be home, set customer_unavailable=true and override_intent='cancel' (unless a clear new slot is provided, then 'reschedule').\n"
            "- If the customer says 'do not call me again' / DND, set do_not_call=true and override_intent='opt_out'.\n"
            "- If the customer reports burning smell, smoke, sparks, shock, or gas leak, set urgency='critical' and safety_hazard=true.\n"
            "- Put any direct pricing or FAQ question into customer_question.\n"
            "{format_hint}",
        ),
        (
            "human",
            "Appliance on booking: {appliance_type}\n"
            "Original DTMF action: {call_outcome}\n"
            "Customer reply: {customer_message}",
        ),
    ]
)

SAFETY_HAZARD_PATTERNS = (
    r"burning smell",
    r"\bburning\b",
    r"\bsmoke\b",
    r"\bspark(?:s|ing)?\b",
    r"\belectric shock\b",
    r"\bshock\b",
    r"\bgas leak\b",
    r"\bfire\b",
    r"short circuit",
    r"jalne ki badbu",
    r"jal raha",
    r"\bdhua\b",
    r"chingari",
    r"current lag",
    r"जलने की बदबू",
    r"धुआं",
    r"चिंगारी",
    r"शॉर्ट सर्किट",
    r"गैस लीक",
    r"करंट",
)

UNAVAILABLE_PATTERNS = (
    r"will not be home",
    r"won'?t be home",
    r"not be home",
    r"not at home",
    r"no one (?:is|will be) home",
    r"out of town",
    r"travelling",
    r"ghar pe nahi",
    r"ghar par nahi",
    r"koi nahi rahega",
    r"घर पर नहीं",
)

AMBIGUOUS_TIME_PATTERNS = (
    r"after lunch",
    r"\bsometime\b",
    r"\bmaybe\b",
    r"\banytime\b",
    r"\blater\b",
    r"whenever",
    r"dopahar ke baad",
    r"kabhi bhi",
    r"shayad",
    r"दोपहर के बाद",
    r"शायद",
)

SLOT_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(?:0?9|nine)(?::00)?\s*(?:-|–|to|se|से)\s*(?:11|eleven)(?::00)?|09:00\s*[-–]\s*11:00", "09:00-11:00"),
    (r"(?:11|eleven)(?::00)?\s*(?:-|–|to|se|से)\s*(?:0?1|13|one)(?::00)?|11:00\s*[-–]\s*13:00", "11:00-13:00"),
    (r"(?:0?2|14|two)(?::00)?\s*(?:-|–|to|se|से)\s*(?:0?4|16|four)(?::00)?|14:00\s*[-–]\s*16:00", "14:00-16:00"),
    (r"(?:0?4|16|four)(?::00)?\s*(?:-|–|to|se|से)\s*(?:0?6|18|six)(?::00)?|16:00\s*[-–]\s*18:00", "16:00-18:00"),
)

SAME_SLOT_PATTERN = (
    r"\b(?:same slot|same time|existing slot|scheduled slot|booked slot|"
    r"keep (?:my |the )?slot|current slot|yahi slot|yahi time|same hi)\b"
)


def _detect_language(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    hinglish_markers = (
        "hai", "nahi", "paas", "saamne", "baje", "subah", "shaam", "kar", "raha",
        "rahi", "paani", "ghar", "jaiye", "aao", "mera", "mere", "kal", "bilkul",
    )
    hits = sum(1 for tok in hinglish_markers if re.search(rf"\b{tok}\b", text.lower()))
    return "hinglish" if hits >= 2 else "en"


def _extract_slot(text: str, scheduled_slot: str | None = None) -> tuple[str | None, str | None, bool]:
    lower = text.lower()
    for pat, canonical in SLOT_PATTERNS:
        m = re.search(pat, lower)
        if m:
            ambiguous = any(re.search(ap, lower) for ap in ("maybe", "shayad", "शायद", "not sure"))
            return (None if ambiguous else canonical), m.group(0).strip(), ambiguous

    if scheduled_slot:
        m_same = re.search(SAME_SLOT_PATTERN, lower)
        if m_same:
            ambiguous = any(re.search(ap, lower) for ap in ("maybe", "shayad", "शायद", "not sure"))
            return (None if ambiguous else scheduled_slot), m_same.group(0).strip(), ambiguous

    for pat in AMBIGUOUS_TIME_PATTERNS:
        m = re.search(pat, lower)
        if m:
            # Capture the containing sentence/clause cleanly without slicing words mid-token.
            clauses = re.split(r"(?<=[.?!।])\s+", text.strip())
            containing = next((c.strip(" .") for c in clauses if m.group(0) in c.lower()), text.strip(" ."))
            return None, containing, True

    return None, None, False


def _extract_question(text: str) -> str | None:
    parts = re.split(r"(?<=[.?!।])\s+", text.strip())
    for part in parts:
        cleaned = part.strip()
        if not cleaned:
            continue
        lower = cleaned.lower()
        if "?" in cleaned or any(
            k in lower
            for k in (
                "how much", "what is the cost", "repair cost", "warranty", "visit fee",
                "inspection fee", "charge", "kitna", "kitne", "क्या", "कितना",
            )
        ):
            return cleaned
    return None


def _extract_landmark(text: str, expected_fields: list[str] | None = None) -> str | None:
    patterns = (
        r"(?:landmark|address landmark)\s*[:\-]\s*([^.,।]+)",
        r"(?:near|opposite|next to|behind)\s+([^.,।]+)",
        r"([A-Za-z0-9\s]+(?:ke paas|ke saamne|के पास|के सामने))",
        r"लैंडमार्क\s*[:\-]\s*([^।,]+)",
    )
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            return m.group(1).strip(" .,।")

    # Follow-up convenience: accept a bare location phrase when the agent just asked for a landmark.
    if expected_fields and "address_landmark" in expected_fields:
        clean = text.strip(" .,।")
        lower = clean.lower()
        looks_like_other = (
            not clean
            or len(clean) < 3
            or len(clean) > 100
            or "?" in clean
            or contains_dnd_request(clean)
            or any(re.search(p, lower) for p in SAFETY_HAZARD_PATTERNS)
            or any(re.search(p, lower) for p in UNAVAILABLE_PATTERNS)
            or any(re.search(pat, lower) for pat, _ in SLOT_PATTERNS)
            or bool(re.search(SAME_SLOT_PATTERN, lower))
            or any(re.search(p, lower) for p in AMBIGUOUS_TIME_PATTERNS)
            or any(
                k in lower
                for k in (
                    "not cooling", "not working", "cooling", "leak", "noise", "spin", "drain",
                    "heating", "error", "broken", "टपक", "बदबू", "धुआं", "खराब", "ठंडा",
                )
            )
            or lower in ("yes", "no", "ok", "okay", "sure", "confirm", "confirmed", "haan", "ji", "thanks")
        )
        if not looks_like_other:
            return clean
    return None


def _extract_problem(text: str, appliance_type: str) -> str | None:
    lower = text.lower()
    if contains_dnd_request(text) or any(re.search(p, lower) for p in UNAVAILABLE_PATTERNS):
        if not any(w in lower for w in ("leak", "cool", "smell", "heat", "spin", "drain", "motor", "noise", "टपक", "बदबू")):
            return None

    parts = re.split(r"(?<=[.?!।])\s+", text.strip())
    issue_keywords = (
        "not cooling", "cooling", "not working", "doesn't work", "does not work",
        "stopped working", "not turning on", "won't turn on", "not starting",
        "no power", "dead", "leak", "dripping", "burning", "smoke", "spark",
        "shock", "noise", "loud", "stuck", "motor", "filter", "not heating", "door",
        "error", "drain", "spin", "problem", "issue", "broken", "service", "check",
        "टपक", "बदबू", "धुआं", "खराब", "ठंडा", "आवाज", "बंद", "काम नहीं", "चल नहीं",
        "चालू नहीं", "nahi chal", "kaam nahi", "band ho", "kharab",
    )
    for part in parts:
        cleaned = part.strip()
        if "?" in cleaned:
            continue
        pl = cleaned.lower()
        if any(k in pl for k in issue_keywords):
            return cleaned
    if any(w in lower for w in ("ac ", "fridge", "refrigerator", "microwave", "washing", "purifier")):
        return f"{appliance_type} service requested (details in transcript)"
    return None


def deterministic_extract(
    message: str,
    appliance_type: str,
    *,
    scheduled_slot: str | None = None,
    expected_fields: list[str] | None = None,
) -> ExtractedDetails:
    """Reliable bilingual rule-based extractor used in mock mode and as safety guardrail."""
    clean = (message or "").strip()
    lower = clean.lower()
    lang = _detect_language(clean)

    dnd = contains_dnd_request(clean)
    safety = any(re.search(pat, lower) for pat in SAFETY_HAZARD_PATTERNS)
    unavailable = any(re.search(pat, lower) for pat in UNAVAILABLE_PATTERNS)
    preferred_slot, raw_time, ambiguous = _extract_slot(clean, scheduled_slot=scheduled_slot)
    question = _extract_question(clean)
    landmark = _extract_landmark(clean, expected_fields=expected_fields)
    problem = _extract_problem(clean, appliance_type)

    override_intent = "none"
    if dnd:
        override_intent = "opt_out"
    elif unavailable and not preferred_slot:
        override_intent = "cancel"
    elif unavailable and preferred_slot:
        override_intent = "reschedule"

    hazard_reason = None
    if safety:
        hazard_reason = "Customer reported a potential electrical/fire safety hazard (burning smell/smoke/spark/gas/shock)."

    needs_clarification = bool(ambiguous and not safety and not dnd and override_intent != "cancel")
    confidence = 0.96 if (preferred_slot or dnd or safety or unavailable) else (0.70 if ambiguous else 0.80)

    return ExtractedDetails(
        language=lang,  # type: ignore[arg-type]
        appliance_problem=problem,
        address_landmark=landmark,
        preferred_slot=preferred_slot,  # type: ignore[arg-type]
        time_preference_raw=raw_time,
        slot_ambiguous=ambiguous,
        override_intent=override_intent,  # type: ignore[arg-type]
        customer_unavailable=unavailable,
        do_not_call=dnd,
        urgency="critical" if safety else "normal",
        safety_hazard=safety,
        hazard_reason=hazard_reason,
        customer_question=question,
        confidence=confidence,
        needs_clarification=needs_clarification,
    )


def merge_extracted_details(previous: dict[str, Any] | None, current: ExtractedDetails) -> ExtractedDetails:
    """Carry forward already-collected details across multi-turn follow-ups in the same call."""
    if not previous:
        return current
    updates: dict[str, Any] = {}
    if not current.appliance_problem and previous.get("appliance_problem"):
        updates["appliance_problem"] = previous["appliance_problem"]
    if not current.address_landmark and previous.get("address_landmark"):
        updates["address_landmark"] = previous["address_landmark"]
    if not current.preferred_slot and not current.slot_ambiguous and previous.get("preferred_slot"):
        updates["preferred_slot"] = previous["preferred_slot"]
        if not current.time_preference_raw and previous.get("time_preference_raw"):
            updates["time_preference_raw"] = previous["time_preference_raw"]
    if current.preferred_slot:
        updates["slot_ambiguous"] = False
        updates["needs_clarification"] = False
    return current.model_copy(update=updates) if updates else current


def apply_safety_guardrails(
    extracted: ExtractedDetails,
    raw_message: str,
    appliance_type: str,
    *,
    scheduled_slot: str | None = None,
    expected_fields: list[str] | None = None,
) -> ExtractedDetails:
    """Defense-in-depth: never let a small LLM miss DND, safety hazards, or explicit retractions."""
    det = deterministic_extract(
        raw_message,
        appliance_type,
        scheduled_slot=scheduled_slot,
        expected_fields=expected_fields,
    )
    updates: dict[str, Any] = {}
    if det.do_not_call and not extracted.do_not_call:
        updates["do_not_call"] = True
        updates["override_intent"] = "opt_out"
    if det.safety_hazard and not extracted.safety_hazard:
        updates["safety_hazard"] = True
        updates["urgency"] = "critical"
        updates["hazard_reason"] = det.hazard_reason
    if det.customer_unavailable and not extracted.customer_unavailable:
        updates["customer_unavailable"] = True
        if extracted.override_intent == "none":
            updates["override_intent"] = det.override_intent
    if det.slot_ambiguous and not extracted.preferred_slot:
        updates["slot_ambiguous"] = True
        updates["needs_clarification"] = True
        updates["time_preference_raw"] = extracted.time_preference_raw or det.time_preference_raw
    if det.customer_question and not extracted.customer_question:
        updates["customer_question"] = det.customer_question
    if not extracted.preferred_slot and det.preferred_slot and not extracted.slot_ambiguous:
        updates["preferred_slot"] = det.preferred_slot
        updates["time_preference_raw"] = extracted.time_preference_raw or det.time_preference_raw
    if not extracted.address_landmark and det.address_landmark:
        updates["address_landmark"] = det.address_landmark
    if not extracted.appliance_problem and det.appliance_problem:
        updates["appliance_problem"] = det.appliance_problem
    return extracted.model_copy(update=updates) if updates else extracted


class DetailAgent:
    """LangChain-powered extractor converting Hindi/English customer text to ExtractedDetails JSON."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.llm = build_chat_model(settings)

    def __call__(self, state: VoiceAgentState) -> dict[str, Any]:
        # Support intentional failure injection strictly for the failed LangSmith trace demo.
        if state.get("inject_failure") == "detail_llm_timeout":
            raise RuntimeError(
                "Simulated LLM provider failure: 504 Gateway Timeout while extracting structured JSON "
                f"for visit {state['visit_id']}"
            )

        message = (state.get("customer_message") or "").strip()
        appliance_type = state["appliance_type"]
        call_outcome = state.get("call_outcome", "confirmed")
        scheduled_slot = state.get("scheduled_slot")
        expected_fields = state.get("expected_fields") or []
        previous_extracted = state.get("previous_extracted")

        if self.llm is not None:
            try:
                extracted = invoke_structured(
                    self.llm,
                    DETAIL_EXTRACTION_PROMPT,
                    {
                        "appliance_type": appliance_type,
                        "call_outcome": call_outcome,
                        "customer_message": message,
                        "format_hint": "",
                    },
                    ExtractedDetails,
                )
                extracted = apply_safety_guardrails(
                    extracted,
                    message,
                    appliance_type,
                    scheduled_slot=scheduled_slot,
                    expected_fields=expected_fields,
                )
                mode = f"llm:{self.settings.llm_provider}"
            except Exception as exc:
                extracted = deterministic_extract(
                    message,
                    appliance_type,
                    scheduled_slot=scheduled_slot,
                    expected_fields=expected_fields,
                )
                mode = f"fallback_deterministic ({type(exc).__name__})"
        else:
            extracted = deterministic_extract(
                message,
                appliance_type,
                scheduled_slot=scheduled_slot,
                expected_fields=expected_fields,
            )
            mode = "mock_deterministic"

        extracted = merge_extracted_details(previous_extracted, extracted)

        # Determine conditional edge: run RAG node if customer asked a question!
        route = "rag_node" if extracted.customer_question else "decision_agent"

        return {
            "extracted_details": extracted.model_dump(),
            "route_next": route,
            "transcript": [{"speaker": "customer", "text": message}],
            "audit_events": [
                {
                    "node": "detail_agent",
                    "event": "extracted_json",
                    "mode": mode,
                    "language": extracted.language,
                    "appliance_problem": extracted.appliance_problem,
                    "address_landmark": extracted.address_landmark,
                    "preferred_slot": extracted.preferred_slot,
                    "override_intent": extracted.override_intent,
                    "safety_hazard": extracted.safety_hazard,
                    "do_not_call": extracted.do_not_call,
                    "has_question": bool(extracted.customer_question),
                }
            ],
        }
