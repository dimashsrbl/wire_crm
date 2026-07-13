from datetime import datetime, timezone

from backend.sla_utils import add_business_hours, business_hours_between


def test_add_business_hours_same_day():
    start = datetime(2026, 7, 13, 10, 0, tzinfo=timezone.utc)  # Monday
    end = add_business_hours(start, 2)
    diff = business_hours_between(start, end)
    assert 1.9 <= diff <= 2.1
