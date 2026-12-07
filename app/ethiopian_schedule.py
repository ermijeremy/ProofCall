"""Deterministic Ethiopian campaign dates and spoken Addis Ababa clock times.

New recruitment schedules store Ethiopian dates and local time wording directly.
Gregorian conversion is retained only for legacy records and calendar validation.
Calendar epoch/cycle follow Unicode ICU EthiopicCalendar/CECalendar.
"""
from datetime import date
import re

MONTHS = ("መስከረም", "ጥቅምት", "ኅዳር", "ታኅሣሥ", "ጥር", "የካቲት", "መጋቢት",
          "ሚያዝያ", "ግንቦት", "ሰኔ", "ሐምሌ", "ነሐሴ", "ጳጉሜን")
HOURS = ("አሥራ ሁለት", "አንድ", "ሁለት", "ሦስት", "አራት", "አምስት", "ስድስት",
         "ሰባት", "ስምንት", "ዘጠኝ", "አሥር", "አሥራ አንድ")
ONES = ("", "አንድ", "ሁለት", "ሦስት", "አራት", "አምስት", "ስድስት", "ሰባት", "ስምንት", "ዘጠኝ")
TENS = ("", "አሥር", "ሃያ", "ሰላሳ", "አርባ", "ሃምሳ")


def ethiopian_date(value: date) -> tuple[int, int, int]:
    cycles, remainder = divmod(value.toordinal() + 1721425 - 1723856, 1461)
    year = cycles * 4 + remainder // 365 - remainder // 1460
    day_of_year = 365 if remainder == 1460 else remainder % 365
    return year, day_of_year // 30 + 1, day_of_year % 30 + 1


def ethiopian_date_label(value: date) -> str:
    year, month, day = ethiopian_date(value)
    return f"{MONTHS[month - 1]} {day}፣ {year} ዓ.ም."


def _minute_words(minute: int) -> str:
    if minute < 13:
        return HOURS[minute % 12] if minute else ""
    if minute < 20:
        return "አሥራ " + ONES[minute - 10]
    tens, ones = divmod(minute, 10)
    return TENS[tens] + (" " + ONES[ones] if ones else "")


def ethiopian_session(value: str, convention: str) -> str:
    """Convert explicit 24-hour local time once, preserving already-local wording."""
    if not value.strip() or convention == "ethiopian":
        return value.strip()
    match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*(am|pm)?\s*(morning|afternoon|evening|night)?\s*(?:\(24-hour clock\))?\s*", value, re.I)
    if not match:
        raise ValueError("Use an explicit session time such as 08:30 morning or 13:30 afternoon before converting to Ethiopian time")
    hour, minute = int(match[1]), int(match[2])
    if minute > 59 or hour > 23:
        raise ValueError("Session hours must be 00–23 and minutes 00–59")
    meridiem = (match[3] or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            raise ValueError("AM/PM session hours must be 1–12")
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    period = (match[4] or "").lower()
    if (period == "morning" and hour >= 12) or (period == "afternoon" and not 12 <= hour < 18) or (period == "evening" and hour < 18) or (period == "night" and 6 <= hour < 18):
        raise ValueError("Session time and morning/afternoon wording disagree")
    prefix = "ከጠዋቱ" if 6 <= hour < 12 else "ከቀኑ" if 12 <= hour < 18 else "ከምሽቱ" if 18 <= hour else "ከሌሊቱ"
    local_hour = (hour - 6) % 12
    return f"{prefix} {HOURS[local_hour]} ሰዓት" + (f" ከ{_minute_words(minute)} ደቂቃ" if minute else "")


def validate_ethiopian_date(value: str) -> tuple[int, int, int]:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Use Ethiopian YYYY-MM-DD, for example 2019-04-06")
    year, month, day = map(int, value.split("-"))
    maximum = (6 if year % 4 == 3 else 5) if month == 13 else 30
    if not 1 <= year <= 9999 or not 1 <= month <= 13 or not 1 <= day <= maximum:
        raise ValueError("Use a valid Ethiopian date; Pagume has five or six days")
    return year, month, day


def local_date_label(value: str) -> str:
    year, month, day = validate_ethiopian_date(value)
    return f"{MONTHS[month - 1]} {day}፣ {year} ዓ.ም."


def validate_local_session(value: str) -> str:
    """Accept local wording as supplied; never shift the entered hour."""
    if not value:
        return value
    periods = ("ከጠዋቱ", "ከቀኑ", "ከምሽቱ", "ከሌሊቱ")
    if sum(value.count(p) for p in periods) != 1 or not value.startswith(periods):
        raise ValueError("Include ከጠዋቱ / ከቀኑ / ከምሽቱ / ከሌሊቱ in each Ethiopian session time")
    if re.search(r"\b(?:am|pm|24.?hour|EAT)\b", value, re.I):
        raise ValueError("Enter Ethiopian local time without AM/PM or international clock labels")
    numbers = re.findall(r"[0-9]+", value)
    if numbers and (len(numbers) > 2 or not 1 <= int(numbers[0]) <= 12 or
                    (len(numbers) == 2 and not 0 <= int(numbers[1]) <= 59)):
        raise ValueError("Ethiopian session hours must be 1–12 and minutes 00–59")
    for match in re.finditer(r"([0-9]+):([0-9]+)", value):
        if not 1 <= int(match[1]) <= 12 or len(match[2]) != 2 or not 0 <= int(match[2]) <= 59:
            raise ValueError("Ethiopian session hours must be 1–12 and minutes 00–59")
    body = value.split(' ', 1)[1].strip() if ' ' in value else ''
    numeric = re.fullmatch(r"([0-9]{1,2})(?::([0-9]{2}))?(?: ሰዓት)?", body)
    if not numeric:
        hours = '|'.join(re.escape(hour) for hour in HOURS)
        minutes = '|'.join(re.escape(_minute_words(m)) for m in range(1, 60))
        if not re.fullmatch(rf"(?:{hours}) ሰዓት(?: ከ(?:{minutes}) ደቂቃ)?", body):
            raise ValueError("Enter a complete Ethiopian time such as ከጠዋቱ 2:30 or its spoken wording")
    return value


def spoken_schedule(config) -> dict[str, str]:
    label = (local_date_label(config.training_date) if config.training_calendar == "ethiopian"
             else ethiopian_date_label(date.fromisoformat(config.training_date)))
    return {"training_date": label,
            "session_one": ethiopian_session(config.session_one, config.clock_convention),
            "session_two": ethiopian_session(config.session_two, config.clock_convention),
            "clock_convention": "ethiopian"}
