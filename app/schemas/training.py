"""Dashboard wire contract for TeleExpert's distinct training campaign.

The authoritative TOML is loaded by TeleExpert; no copied live prompt here.
"""

from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool

TrainingTopic = Literal[
    "company",
    "orientation",
    "training_type",
    "start_date",
    "start_time",
    "duration",
    "location",
    "building_room",
    "fees",
    "identification",
    "materials",
    "transportation",
    "curriculum",
    "employment",
    "certificates",
    "availability",
    "alternatives",
    "callback",
    "other",
]

CAMPAIGN_ID = "post_orientation_sales_training"
POLICY = "besingularity-post-orientation-v1"


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str
    quote: str = Field(min_length=1, max_length=2000)
    speaker: Literal["caller", "assistant"]
    turn_index: int = Field(ge=0)


class DeliveryEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str
    response_id: str
    parts: list[
        Literal[
            "training_type",
            "start_date",
            "duration",
            "start_time",
            "city",
            "venue",
            "building",
            "room",
            "identification",
            "free_training",
        ]
    ]


class TrainingResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intelligence: "TrainingIntelligence | None" = None
    identity_status: Literal["confirmed", "wrong_person", "unknown"]
    permission_status: Literal["granted", "declined", "unknown"]
    orientation_attendance: Literal["yes", "no", "unknown"]
    training_invitation_status: Literal[
        "completed", "partial", "not_offered", "unknown"
    ]
    attendance_availability: Literal["available", "unavailable", "unknown"]
    training_declined: Literal["yes", "no", "unknown"]
    transcript_status: Literal["available", "partial", "unavailable", "unknown"]
    outcome: Literal[
        "do_not_contact",
        "stop_requested",
        "wrong_person",
        "callback_requested",
        "busy",
        "orientation_not_attended",
        "permission_declined",
        "training_declined",
        "unavailable_for_training",
        "training_invitation_delivered",
        "training_invitation_partial",
        "incomplete",
    ]
    callback_request: str = Field(max_length=2000)
    do_not_contact: StrictBool
    questions_asked: list[str] = Field(max_length=20)
    unresolved_questions: list[str] = Field(max_length=20)
    recognition_uncertainties: list[str] = Field(max_length=20)
    summary: str = Field(max_length=2000)
    evidence: list[Evidence] = Field(max_length=40)
    delivery_evidence: list[DeliveryEvidence] = Field(max_length=40)


def validate_training_activation(config, *, now=None):
    today = (
        (now or datetime.now(ZoneInfo("Africa/Addis_Ababa")))
        .astimezone(ZoneInfo("Africa/Addis_Ababa"))
        .date()
    )
    try:
        target = date.fromisoformat(config.training_start_date_iso)
    except (ValueError, TypeError):
        raise ValueError("Set the actual Gregorian training start date") from None
    if target != today + timedelta(days=1):
        raise ValueError(
            "This approved training date phrase requires tomorrow in Addis Ababa"
        )
    if not config.training_day_period_confirmed:
        raise ValueError(
            "Confirm 03:00 Ethiopian daytime = 09:00 EAT before preparation"
        )
    import re

    if not re.fullmatch(r"0[0-9]{9}", config.callback_number):
        raise ValueError("Use the approved ten-digit company callback")


def payload(config):
    return {
        "name": config.name,
        "definition": {
            "provider": "gemini_live",
            "instructions": "Use the registered post-orientation training campaign content. Backend resolves its canonical TOML.",
            "language": "am",
            "voice": config.voice,
            "end_when_task_complete": False,
            "default_response_format": "both",
            "variable_schema": {
                "type": "object",
                "properties": {"recipient_name": {"type": "string"}},
                "required": ["recipient_name"],
                "additionalProperties": False,
            },
            "metadata": {
                "teleexpert_runtime_policy": POLICY,
                "campaign_id": CAMPAIGN_ID,
                **({'training_execution_mode':config.training_execution_mode} if config.training_execution_mode!='baseline' else {}),
                "training_settings": {
                    "start_date_iso": config.training_start_date_iso,
                    "day_period_operator_confirmed": config.training_day_period_confirmed,
                    "callback_number": config.callback_number,
                },
            },
        },
    }


def supports(capabilities,execution_mode='baseline'):
    providers = capabilities.get("providers", [])
    if isinstance(providers, dict):
        providers = list(providers.values())
    if not providers:
        providers = [capabilities]
    return any(
        isinstance(p, dict)
        and POLICY in p.get("supported_runtime_policies", [])
        and type(p.get("runtime_policy_revisions", {}).get(POLICY)) is int
        and p["runtime_policy_revisions"][POLICY] >= 1
        and (execution_mode=='baseline' or execution_mode in p.get('training_execution_modes',[]))
        for p in providers
    )


# Strict, evidence-bearing intelligence contract; original-language quotes remain intact.
class StrictRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Anchor(StrictRecord):
    quote: str = Field(max_length=2000)
    turn_index: int = Field(ge=-1)


class TrainingQuestion(StrictRecord):
    id: str = Field(max_length=80)
    quote: str = Field(min_length=1, max_length=2000)
    turn_index: int = Field(ge=0)
    language: Literal["am", "en", "mixed", "unknown"]
    english_meaning: str = Field(max_length=500)
    topic: TrainingTopic
    subtopic: str = Field(max_length=100)
    answer_quote: str = Field(max_length=2000)
    answer_turn_index: int = Field(ge=-1)
    status: Literal[
        "correct",
        "partial",
        "incorrect",
        "unanswered",
        "information_unavailable",
        "cannot_evaluate",
    ]
    repeat_reason: Literal[
        "hearing",
        "incomplete_answer",
        "clarification",
        "transcription_duplication",
        "unknown",
    ]


class TrainingStatement(Anchor):
    kind: Literal["concern", "important"]
    topic: TrainingTopic
    english_meaning: str = Field(max_length=500)


class TrainingComponent(Anchor):
    part: Literal[
        "training_type",
        "start_date",
        "duration",
        "start_time",
        "city",
        "venue",
        "building",
        "room",
        "identification",
        "free_training",
    ]
    status: Literal["correct", "incorrect", "partial", "missing", "uncertain"]


class TrainingQuality(Anchor):
    dimension: Literal[
        "adherence",
        "factual_accuracy",
        "completeness",
        "understanding",
        "question_answering",
        "amharic_naturalness",
        "privacy",
        "termination",
        "conciseness",
        "interruption_handling",
    ]
    status: Literal["evaluated", "not_applicable", "unevaluated"]
    score: float = Field(ge=0, le=100, allow_inf_nan=False)
    explanation: str = Field(max_length=500)
    improvement: str = Field(max_length=500)


class TrainingViolation(Anchor):
    kind: Literal[
        "wrong_person_invitation",
        "orientation_denial_invitation",
        "unauthorized_disclosure",
        "persuasion_after_refusal",
        "ignored_stop",
        "fabricated_facts",
        "incorrect_fee",
        "incorrect_location_time",
        "attendance_registration",
        "callback_promise",
        "private_information",
        "premature_termination",
    ]


class DetailedTrainingSummary(StrictRecord):
    overview: str = Field(max_length=2000)
    identity_permission: str = Field(max_length=2000)
    orientation: str = Field(max_length=2000)
    invitation: str = Field(max_length=2000)
    questions_answers: str = Field(max_length=2000)
    concerns_availability: str = Field(max_length=2000)
    unresolved: str = Field(max_length=2000)
    closing: str = Field(max_length=2000)
    uncertainties: str = Field(max_length=2000)


class BusinessAnswer(StrictRecord):
    question_id: str = Field(max_length=80)
    summary: str = Field(max_length=500)
    status: str = Field(max_length=50)


class BusinessAction(StrictRecord):
    action: Literal["review_callback", "verify_answer", "review_invitation", "review_violation", "review_recognition"]
    source_index: int = Field(ge=-1)
    text: str | None = Field(default=None, max_length=500)


class BusinessFinding(StrictRecord):
    source: Literal["statement", "question", "component", "violation", "callback", "recognition", "contact_preference"]
    source_index: int = Field(ge=-1)
    text: str = Field(min_length=1, max_length=700)


class TrainingBusiness(StrictRecord):
    version: Literal["business-1", "business-2"]
    summary: str = Field(max_length=700)
    basis: dict[str, str]
    findings: list[BusinessFinding] | None = Field(default=None, max_length=20)
    answers: list[BusinessAnswer] = Field(max_length=40)
    follow_up: list[BusinessAction] = Field(max_length=12)


class TrainingIntelligence(StrictRecord):
    business: TrainingBusiness | None = None
    short_summary: str = Field(max_length=2000)
    detailed_summary: DetailedTrainingSummary
    questions: list[TrainingQuestion] = Field(max_length=40)
    statements: list[TrainingStatement] = Field(max_length=40)
    components: list[TrainingComponent] = Field(max_length=10)
    quality: list[TrainingQuality] = Field(max_length=10)
    critical_violations: list[TrainingViolation] = Field(max_length=20)


TrainingResult.model_rebuild()
