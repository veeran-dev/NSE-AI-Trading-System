from datetime import date, datetime
from zoneinfo import ZoneInfo

from trader.clock import AsiaKolkataClock


def test_clock_returns_timezone_aware_ist():
    clock = AsiaKolkataClock()
    now = clock.now()
    assert now.tzinfo is not None
    assert str(now.tzinfo) == "Asia/Kolkata"


def test_clock_accepts_fixed_now():
    fixed = datetime(2027, 1, 4, 9, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
    clock = AsiaKolkataClock(fixed=fixed)
    assert clock.now() == fixed
