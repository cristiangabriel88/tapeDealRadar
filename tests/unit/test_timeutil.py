from datetime import UTC, date, datetime

from retroradar.timeutil import ensure_utc, humanize_age, local_date, to_local


def test_summer_time_is_utc_plus_3():
    assert to_local(datetime(2026, 7, 1, 5, 0, tzinfo=UTC)).hour == 8


def test_winter_time_is_utc_plus_2():
    assert to_local(datetime(2026, 12, 1, 6, 0, tzinfo=UTC)).hour == 8


def test_local_date_rolls_over_before_utc_midnight():
    # 22:30 UTC on 31 Dec is already 1 Jan in Bucharest (UTC+2).
    assert local_date(datetime(2026, 12, 31, 22, 30, tzinfo=UTC)) == date(2027, 1, 1)


def test_naive_datetimes_are_treated_as_utc():
    assert ensure_utc(datetime(2026, 1, 1, 12, 0)).tzinfo is UTC


def test_humanize_age():
    now = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)
    assert humanize_age(None) == "never"
    assert humanize_age(datetime(2026, 11, 17, 11, 58, tzinfo=UTC), now) == "2 min ago"
    assert humanize_age(datetime(2026, 11, 15, 12, 0, tzinfo=UTC), now) == "2 d ago"
