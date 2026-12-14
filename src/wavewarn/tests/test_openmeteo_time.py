from datetime import datetime, timezone

from wavewarn.utils.openmeteo_time import (
    current_hour_index, local_now, local_today_iso,
)

IST = 19800  # +05:30


def _payload():
    times = [f"2026-12-01T{h:02d}:00" for h in range(24)] + \
            [f"2026-12-02T{h:02d}:00" for h in range(24)]
    return {"utc_offset_seconds": IST, "hourly": {"time": times}}


def test_current_hour_is_not_midnight():
    # 09:00 UTC == 14:30 IST  -> local hour 14
    now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    assert current_hour_index(_payload(), now) == 14


def test_local_date_can_differ_from_utc_date():
    # 20:00 UTC on Dec 1 is 01:30 on Dec 2 in India.
    now = datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc)
    assert local_today_iso(_payload(), now) == "2026-12-02"
    assert current_hour_index(_payload(), now) == 25   # 2026-12-02T01:00


def test_falls_back_to_zero_when_hour_missing():
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert current_hour_index(_payload(), now) == 0


def test_no_offset_defaults_to_utc():
    now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    assert local_now({}, now).hour == 9
