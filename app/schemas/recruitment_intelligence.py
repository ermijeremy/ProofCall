"""Only findings established by BeSingularity's three-path invitation pitch."""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator
from app.schemas.scheduling import ScheduleInput


class PitchEvidence(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    field: Literal['identity_status','interest','invitation_status','callback_request','do_not_contact','conversation_status']
    quote: str = Field(min_length=1, max_length=500)
    turn_index: int = Field(ge=0, le=10000)


class PitchFindings(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    identity_status: Literal['confirmed','wrong_person','unknown'] = 'unknown'
    interest: Literal['yes','no','unknown'] = 'unknown'
    invitation_status: Literal['offered','not_offered','unknown'] = 'unknown'
    callback_request: str = Field(default='', max_length=500)
    do_not_contact: StrictBool = False
    conversation_status: Literal['busy','permission_declined','stop_requested','unknown'] = 'unknown'
    summary: str = Field(default='', max_length=1000)



class PitchResult(PitchFindings):
    outcome: Literal['interested','not_interested','wrong_person','callback_requested','stop_requested','busy','permission_declined','incomplete']
    evidence: list[PitchEvidence] = Field(default_factory=list, max_length=30)
    recognition_uncertainties: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode='before')
    @classmethod
    def empty_callback_sentinel(cls, value):
        if isinstance(value, dict):
            callback = value.get('callback_request')
            if (isinstance(callback, str) and callback.strip().casefold() in {'null', 'none', 'n/a'}
                    and value.get('outcome') != 'callback_requested'
                    and isinstance(value.get('evidence', []), list)
                    and not any(isinstance(e, dict) and e.get('field') == 'callback_request'
                                for e in value.get('evidence', []))):
                return {**value, 'callback_request': ''}
        return value

    @model_validator(mode='after')
    def consistent_outcome(self):
        if self.outcome != pitch_outcome(self.model_dump()):
            raise ValueError('Outcome contradicts the established pitch findings')
        return self


def pitch_outcome(value):
    if value.get('do_not_contact'): return 'stop_requested'
    if value.get('identity_status')=='wrong_person': return 'wrong_person'
    if value.get('conversation_status')=='stop_requested': return 'stop_requested'
    if value.get('callback_request'): return 'callback_requested'
    if value.get('conversation_status') in {'busy','permission_declined'}: return value['conversation_status']
    if value.get('identity_status')=='confirmed':
        if value.get('interest')=='yes': return 'interested'
        if value.get('interest')=='no': return 'not_interested'
    return 'incomplete'


def historical_pitch_result(value):
    """Project old stored contracts into current findings; keep raw audit records intact."""
    if not isinstance(value,dict) or 'conversation_status' in value:
        return value
    allowed=set(PitchResult.model_fields)
    if set(value)-allowed-{'unresolved_questions','work_preference','attendance_intent','preferred_session'}:
        return value
    result={k:v for k,v in value.items() if k in allowed}
    result['evidence']=[e for e in value.get('evidence',[]) if isinstance(e,dict)
                        and e.get('field') in set(PitchFindings.model_fields)-{'summary'}]
    return result


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_version: int = Field(ge=1, strict=True)
    findings: PitchFindings
    reason: str = Field(min_length=10, max_length=1000)
    recording_reviewed: StrictBool

    @field_validator('recording_reviewed')
    @classmethod
    def attestation(cls, value):
        if value is not True: raise ValueError('Review the saved recording before approving findings')
        return value


class FollowUpUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_version: int = Field(ge=1, strict=True)
    status: Literal['open','in_progress','completed','cancelled']
    owner: str = Field(default='', max_length=80)
    due_at: datetime | None = None
    reason: str = Field(min_length=5, max_length=1000)


class CallbackScheduleInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_version: int = Field(ge=1, strict=True)
    schedule: ScheduleInput


class CandidateLinkInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    target_candidate_id: str = Field(max_length=80, min_length=1)
    reason: str = Field(min_length=10, max_length=1000)
