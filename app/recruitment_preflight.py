"""New-v6 operational checks; never rewrite stored campaign/schedule snapshots."""
from datetime import datetime
from zoneinfo import ZoneInfo
from app.ethiopian_schedule import ethiopian_date, validate_local_session, HOURS, _minute_words, ethiopian_session


def session_minutes(value: str, convention: str) -> int | None:
    if not value:
        return None
    text = ethiopian_session(value, convention)
    validate_local_session(text)
    period, body = text.split(' ', 1)
    import re
    numeric = re.fullmatch(r'(\d{1,2})(?::(\d{2}))?(?: ሰዓት)?', body)
    if numeric:
        hour, minute = int(numeric[1]), int(numeric[2] or 0)
    else:
        hour_text, _, rest = body.partition(' ሰዓት')
        hour = HOURS.index(hour_text) or 12
        minute = next((m for m in range(1,60) if rest == f' ከ{_minute_words(m)} ደቂቃ'), 0)
    early = period in {'ከጠዋቱ','ከምሽቱ'}
    if (early and hour not in {12,1,2,3,4,5,6}) or (not early and hour not in {6,7,8,9,10,11,12}):
        raise ValueError('Session hour conflicts with its Ethiopian morning/day/evening/night period')
    wall_hour = (hour + 6) % 12
    if period == 'ከጠዋቱ' and hour == 6:
        wall_hour = 12
    if period in {'ከቀኑ','ከምሽቱ'}:
        wall_hour += 12
    if period == 'ከምሽቱ' and hour == 6:
        wall_hour = 0
    # Twelve o'clock local is six o'clock international in that half-day.
    return wall_hour * 60 + minute


def validate_activation(config, *, now=None):
    if config.purpose == 'post_orientation_sales_training':
        from app.schemas.training import validate_training_activation
        return validate_training_activation(config, now=now)
    if config.purpose != 'recruitment' or config.conversation_policy != 'natural-v6':
        return
    now = (now or datetime.now(ZoneInfo(config.timezone))).astimezone(ZoneInfo(config.timezone))
    today = now.astimezone(ZoneInfo(config.timezone)).date()
    for value in (config.training_location, config.contact_source):
        lower = value.casefold()
        if any(marker in lower for marker in ('sample', '{{', '}}', '___', 'replace truthfully')):
            raise ValueError('Replace sample/placeholder campaign facts before activating natural-v6')
    if config.training_calendar == 'ethiopian':
        target = tuple(map(int, config.training_date.split('-')))
        current = ethiopian_date(today)
    else:
        from datetime import date
        target, current = date.fromisoformat(config.training_date), today
    if target < current:
        raise ValueError('Training date is in the past; review the campaign before calling')
    first = session_minutes(config.session_one, config.clock_convention)
    second = session_minutes(config.session_two, config.clock_convention)
    if first is not None and second is not None and first >= second:
        raise ValueError('Session alternatives must be distinct and in chronological order')
    if target == current and min(m for m in (first, second) if m is not None) <= now.hour*60 + now.minute:
        raise ValueError('A configured training session has passed today; review the campaign before calling')
