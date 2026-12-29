from datetime import date, datetime, timedelta, timezone

import pandas as pd

import kite_data


IST = timezone(timedelta(hours=5, minutes=30))


def candle(day, open_price=100, high=102, low=99, close=101):
    return {
        "date": pd.Timestamp(datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST)),
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume": 1000,
    }


class FakeFetcher:
    def __init__(self, frames):
        self.frames = frames
        self.calls = []

    def candles(self, token, start, end, interval):
        self.calls.append((token, start, end, interval))
        rows = [
            row for row in self.frames
            if start <= row["date"].date() <= end
        ]
        return pd.DataFrame(rows, columns=kite_data.COLUMNS)


def test_last_complete_day_uses_four_pm_ist_cutoff():
    day = date(2026, 12, 29)
    assert kite_data.last_complete_day(datetime(2026, 12, 29, 15, 59, tzinfo=IST)) == day - timedelta(days=1)
    assert kite_data.last_complete_day(datetime(2026, 12, 29, 16, 0, tzinfo=IST)) == day


def test_update_creates_file_and_later_appends_only_new_days(tmp_path):
    first, second = date(2026, 12, 28), date(2026, 12, 29)
    fetcher = FakeFetcher([candle(first), candle(second)])
    path = tmp_path / "5minute" / "RELIANCE.parquet"

    rows, note = kite_data.update(fetcher, 123, path, first, first, "5minute")
    assert (rows, note) == (1, "new")
    rows, note = kite_data.update(fetcher, 123, path, first, second, "5minute")

    result = pd.read_parquet(path)
    assert (rows, note) == (1, "updated")
    assert list(result["date"].dt.date) == [first, second]
    assert fetcher.calls[-1][1:3] == (first, second)


def test_update_redownloads_when_saved_prices_were_adjusted(tmp_path):
    day = date(2026, 12, 28)
    path = tmp_path / "day" / "RELIANCE.parquet"
    kite_data.save(pd.DataFrame([candle(day)]), path)
    adjusted = candle(day, open_price=90, high=92, low=89, close=91)
    fetcher = FakeFetcher([adjusted])

    rows, note = kite_data.update(fetcher, 123, path, day, day + timedelta(days=1), "day")

    assert rows == 1
    assert note == "prices re-adjusted, downloaded again"
    assert fetcher.calls[-1][1] == day
    assert pd.read_parquet(path).iloc[0]["close"] == 91


def test_problems_reports_ohlc_duplicates_missing_days_and_large_gaps():
    day1, day2, day3 = date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30)
    rows = [
        candle(day1, open_price=100, high=102, low=99, close=101),
        candle(day2, open_price=130, high=129, low=98, close=128),
        candle(day2, open_price=130, high=132, low=127, close=128),
    ]
    data = pd.DataFrame(rows)
    data["date"] = pd.to_datetime(data["date"])
    benchmark = pd.DataFrame(
        {"date": pd.to_datetime([
            datetime(day1.year, day1.month, day1.day, 9, 15, tzinfo=IST),
            datetime(day2.year, day2.month, day2.day, 9, 15, tzinfo=IST),
            datetime(day3.year, day3.month, day3.day, 9, 15, tzinfo=IST),
        ])}
    )

    found = {kind: count for kind, count, _detail in kite_data.problems(data, benchmark, "5minute")}

    assert found["bad_ohlc"] == 1
    assert found["duplicates"] == 1
    assert found["missing_days"] == 1
    assert found["gap_over_20pct"] == 1


def test_muhurat_session_uses_benchmark_count_for_stock():
    day = date(2026, 11, 8)
    rows = []
    for offset in range(12):
        row = candle(day)
        row["date"] += pd.Timedelta(minutes=5 * offset)
        rows.append(row)
    data = pd.DataFrame(rows)
    assert not any(
        kind == "short_days"
        for kind, _, _ in kite_data.problems(data, data, "5minute", symbol="RELIANCE")
    )
