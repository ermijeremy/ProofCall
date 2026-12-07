from datetime import date

import pytest

from app.ethiopian_schedule import ethiopian_date, ethiopian_date_label, ethiopian_session


@pytest.mark.parametrize('gregorian,expected', [
    ('2026-12-15', (2019, 4, 6)),
    ('2026-09-10', (2018, 13, 5)),
    ('2026-09-11', (2019, 1, 1)),
    ('2027-09-11', (2019, 13, 6)),
    ('2027-09-12', (2020, 1, 1)),
    ('2028-02-29', (2020, 6, 21)),
])
def test_ethiopian_calendar_boundaries(gregorian, expected):
    assert ethiopian_date(date.fromisoformat(gregorian)) == expected


def test_orientation_date_label():
    assert ethiopian_date_label(date(2026, 12, 15)) == 'ታኅሣሥ 6፣ 2019 ዓ.ም.'


@pytest.mark.parametrize('international,local', [
    ('08:00 morning', 'ከጠዋቱ ሁለት ሰዓት'),
    ('08:30 morning (24-hour clock)', 'ከጠዋቱ ሁለት ሰዓት ከሰላሳ ደቂቃ'),
    ('13:30 afternoon (24-hour clock)', 'ከቀኑ ሰባት ሰዓት ከሰላሳ ደቂቃ'),
    ('1:30 PM', 'ከቀኑ ሰባት ሰዓት ከሰላሳ ደቂቃ'),
    ('06:00', 'ከጠዋቱ አሥራ ሁለት ሰዓት'),
    ('18:00', 'ከምሽቱ አሥራ ሁለት ሰዓት'),
    ('00:00', 'ከሌሊቱ ስድስት ሰዓት'),
    ('01:05 night', 'ከሌሊቱ ሰባት ሰዓት ከአምስት ደቂቃ'),
    ('08:12', 'ከጠዋቱ ሁለት ሰዓት ከአሥራ ሁለት ደቂቃ'),
])
def test_clock_conversion_and_period(international, local):
    assert ethiopian_session(international, '24h') == local
    assert ethiopian_session(local, 'ethiopian') == local


@pytest.mark.parametrize('invalid', ['25:00', '08:99', '13:30 morning', '08:30 afternoon', 'sometime', '0:30 PM'])
def test_never_guess_ambiguous_or_invalid_clock_times(invalid):
    with pytest.raises(ValueError):
        ethiopian_session(invalid, '24h')


@pytest.mark.parametrize('value', ['2019-04-06', '2019-13-06', '2018-13-05'])
def test_native_ethiopian_schedule_does_not_convert(value, monkeypatch):
    from app import ethiopian_schedule as schedule
    from app.schemas.recruitment import RecruitmentConfig
    def forbidden(*args):
        raise AssertionError('Native Ethiopian schedules must not use Gregorian conversion')
    monkeypatch.setattr(schedule, 'ethiopian_date', forbidden)
    config = RecruitmentConfig(training_calendar='ethiopian', training_date=value,
                               session_one='ከጠዋቱ 2:30', session_two='ከቀኑ 7:30')
    spoken = schedule.spoken_schedule(config)
    assert config.model_dump()['training_date'] == value
    assert spoken['session_one'] == 'ከጠዋቱ 2:30'
    assert spoken['session_two'] == 'ከቀኑ 7:30'


@pytest.mark.parametrize('value', ['2018-13-06', '2019-14-01', '2019-04-31', '0000-01-01', '2019-00-01', '2019-01-00'])
def test_native_date_rejects_invalid_ethiopian_dates(value):
    from app.schemas.recruitment import RecruitmentConfig
    with pytest.raises(ValueError):
        RecruitmentConfig(training_calendar='ethiopian', training_date=value)


@pytest.mark.parametrize('value', ['08:30 AM', '2:30', 'ከጠዋቱ 13:30', 'ከቀኑ 7:60', 'ከጠዋቱ 0:30', 'ከጠዋቱ 2:30 AM'])
def test_native_time_requires_valid_local_hours_and_period(value):
    from app.schemas.recruitment import RecruitmentConfig
    with pytest.raises(ValueError):
        RecruitmentConfig(session_one=value)


@pytest.mark.parametrize('value', ['ከጠዋቱ', 'ከጠዋቱ sometime', 'ከጠዋቱ 2:30 ከቀኑ 7:30', 'ከጠዋቱ 2 30', 'later ከጠዋቱ 2:30'])
def test_native_time_cannot_be_missing_ambiguous_or_freeform(value):
    from app.ethiopian_schedule import validate_local_session
    with pytest.raises(ValueError):
        validate_local_session(value)
