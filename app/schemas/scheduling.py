"""Explicit wall-clock scheduling inputs; no implicit browser timezone."""
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictBool, model_validator


class ScheduleInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start_at: datetime
    expires_at: datetime
    timezone: str = 'Africa/Addis_Ababa'
    window_start: str = Field(default='09:00', pattern=r'^(?:[01][0-9]|2[0-3]):[0-5][0-9]$')
    window_end: str = Field(default='17:00', pattern=r'^(?:[01][0-9]|2[0-3]):[0-5][0-9]$')
    weekdays: list[StrictInt] = Field(default_factory=lambda: [0, 1, 2, 3, 4], min_length=1, max_length=7)
    max_concurrent: int = Field(default=1, ge=1, le=20, strict=True)
    max_attempts: int = Field(default=1, ge=1, le=3, strict=True)
    retry_minutes: int = Field(default=60, ge=30, le=1440, strict=True)
    gateway_group_id: str = Field(default='', max_length=200, pattern=r'^[A-Za-z0-9_-]*$')
    gateway_id: str = Field(default='', max_length=200, pattern=r'^[A-Za-z0-9_-]*$')
    lead_ids: list[str] = Field(default_factory=list, max_length=2000)
    all_eligible: StrictBool = False

    @model_validator(mode='after')
    def valid_plan(self):
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('Choose a valid IANA time zone')
        if self.window_start >= self.window_end:
            raise ValueError('Calling window must end after it starts; overnight windows are not supported')
        if any(type(d) is not int or not 0 <= d <= 6 for d in self.weekdays) or len(set(self.weekdays)) != len(self.weekdays):
            raise ValueError('Weekdays must be unique numbers from Monday=0 to Sunday=6')
        if bool(self.lead_ids) == self.all_eligible or len(set(self.lead_ids)) != len(self.lead_ids):
            raise ValueError('Choose either unique contact IDs or all eligible contacts')
        return self


class ScheduleAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['activate', 'pause', 'cancel']
    expected_revision: int = Field(ge=1, strict=True)
    confirmed: Literal[True]

    @model_validator(mode='before')
    @classmethod
    def explicit_confirmation(cls, data):
        if not isinstance(data, dict) or data.get('confirmed') is not True:
            raise ValueError('Explicit confirmation is required')
        return data
