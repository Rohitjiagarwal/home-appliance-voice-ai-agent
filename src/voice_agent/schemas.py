"""Pydantic models and LangGraph state schema for the Voice AI Agent."""

from __future__ import annotations

from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, Field

TimeSlot = Literal["09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00"]
CallOutcome = Literal[
    "confirmed",
    "cancelled",
    "reschedule",
    "wrong_key",
    "no_answer",
    "dnd_opt_out",
]
Language = Literal["en", "hi", "hinglish"]
OverrideIntent = Literal["none", "cancel", "reschedule", "opt_out"]
UrgencyLevel = Literal["normal", "high", "critical"]

VALID_TIME_SLOTS: tuple[str, ...] = (
    "09:00-11:00",
    "11:00-13:00",
    "14:00-16:00",
    "16:00-18:00",
)

STANDARD_GREETING = (
    "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
)


def append_list(existing: list[dict[str, Any]] | None, new: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """LangGraph reducer for accumulating conversation turns or audit events."""
    return [*(existing or []), *(new or [])]


class ExtractedDetails(BaseModel):
    """Structured JSON extracted from free-text/speech Hindi or English customer replies."""

    language: Language = Field(description="Detected language: en, hi, or hinglish.")
    appliance_problem: str | None = Field(
        default=None,
        description="Clear English summary of the appliance issue reported by the customer.",
    )
    address_landmark: str | None = Field(
        default=None,
        description="Address landmark for technician navigation.",
    )
    preferred_slot: TimeSlot | None = Field(
        default=None,
        description="Exact 2-hour slot only if clearly specified. Otherwise null.",
    )
    time_preference_raw: str | None = Field(
        default=None,
        description="Original wording of any time preference mentioned by the customer.",
    )
    slot_ambiguous: bool = Field(
        default=False,
        description="True if customer gave a vague/tentative time like 'after lunch, maybe'.",
    )
    override_intent: OverrideIntent = Field(
        default="none",
        description="Use cancel/reschedule/opt_out if free text overrides the earlier DTMF key.",
    )
    customer_unavailable: bool = Field(
        default=False,
        description="True if customer says they will not be home or cannot receive the visit.",
    )
    do_not_call: bool = Field(
        default=False,
        description="True if customer explicitly asks not to be called again (DND opt-out).",
    )
    urgency: UrgencyLevel = Field(
        default="normal",
        description="Use critical for burning smell, smoke, sparks, electric shock, or gas leak.",
    )
    safety_hazard: bool = Field(
        default=False,
        description="True when a physical/electrical/fire safety hazard is reported.",
    )
    hazard_reason: str | None = Field(
        default=None,
        description="Short explanation of the safety hazard if safety_hazard is true.",
    )
    customer_question: str | None = Field(
        default=None,
        description="Any direct FAQ or pricing question asked by the customer.",
    )
    confidence: float = Field(
        default=0.85,
        ge=0.0,
        le=1.0,
        description="Confidence score between 0 and 1 for the extracted details.",
    )
    needs_clarification: bool = Field(
        default=False,
        description="True if critical booking info is ambiguous or missing.",
    )


class RAGResult(BaseModel):
    """Grounded FAQ/price-list retrieval answer with strict abstention flag."""

    question: str
    answered: bool = Field(
        description="True ONLY if the exact answer is grounded in FAQ or price list."
    )
    answer: str
    sources: list[str] = Field(default_factory=list)
    top_score: float = 0.0
    escalate_to_human: bool = False


class CallingResult(BaseModel):
    """Structured output of Task 1 Calling Agent."""

    prompt_played: str = STANDARD_GREETING
    answered: bool
    raw_dtmf_input: str | None = None
    call_outcome: CallOutcome
    reply_message: str
    should_collect_details: bool = False
    retry_required: bool = False
    free_slot: bool = False


class DecisionResult(BaseModel):
    """Structured output of Task 3 Decision Agent."""

    decision_status: Literal[
        "confirmed",
        "needs_details",
        "cancelled",
        "cancelled_retracted",
        "human_handoff",
        "escalated_urgent",
        "no_answer_retry",
        "wrong_key_retry",
        "dnd_opt_out",
    ]
    assigned_technician_id: str | None = None
    assigned_technician_name: str | None = None
    assigned_slot: str | None = None
    slot_freed: bool = False
    human_handoff: bool = False
    handoff_priority: Literal["P0_URGENT", "P1_SAFETY", "P2_CLARIFY", "P3_BILLING", "P3_CALLBACK", "P4_COMPLIANCE"] | None = None
    handoff_category: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    alternative_slots: list[dict[str, str]] = Field(default_factory=list)
    decision_reason: str = Field(description="Mandatory crisp one-line reason for the choice.")
    customer_reply: str = ""
    waitlist_promotions: list[dict[str, Any]] = Field(default_factory=list)


class HumanHandoffTicket(BaseModel):
    """Structured payload sent to the human operations / escalation desk."""

    ticket_id: str
    visit_id: str
    customer_id: str
    customer_name: str
    priority: str
    category: str
    summary: str
    recommended_action: str
    customer_message_seen: str
    alternative_slots: list[dict[str, str]] = Field(default_factory=list)


class VoiceAgentState(TypedDict, total=False):
    """Shared LangGraph state flowing through Calling -> Detail -> RAG -> Decision -> HumanHandoff."""

    # Identifiers & context
    run_id: str
    call_id: str
    service_date: str
    visit_id: str
    customer_id: str
    customer_name: str
    customer_phone: str
    appliance_type: str
    scheduled_slot: str
    assigned_technician_id: str | None
    attempt_number: int
    max_dtmf_retries: int
    customer_dnd_active: bool

    # Simulated / live inputs
    answered: bool
    dtmf_input: str | None
    customer_message: str
    inject_failure: str | None
    previous_extracted: dict[str, Any] | None
    expected_fields: list[str]
    require_complete_details: bool

    # Agent outputs
    calling_result: dict[str, Any]
    call_outcome: str
    extracted_details: dict[str, Any]
    rag_result: dict[str, Any]
    decision_result: dict[str, Any]
    handoff_ticket: dict[str, Any] | None

    # Routing & observability flags
    route_next: str
    human_handoff: bool
    final_message: str
    transcript: Annotated[list[dict[str, Any]], append_list]
    audit_events: Annotated[list[dict[str, Any]], append_list]
    error: str | None
