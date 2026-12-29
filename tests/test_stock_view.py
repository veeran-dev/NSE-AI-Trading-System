from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from trader.data.stock_view import StockView


IST = ZoneInfo("Asia/Kolkata")


def write_candles(path: Path):
    path.mkdir(parents=True)
    frame = pd.DataFrame(
        [
            {"date": pd.Timestamp("2027-01-04 09:15:00", tz=IST), "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1000},
            {"date": pd.Timestamp("2027-01-04 09:20:00", tz=IST), "open": 100.5, "high": 102, "low": 100, "close": 101.5, "volume": 1200},
        ]
    )
    frame.to_parquet(path / "RELIANCE.parquet", index=False)


def test_stock_view_hides_unclosed_intraday_candles(tmp_path):
    write_candles(tmp_path / "5minute")
    view = StockView(tmp_path)
    now = datetime(2027, 1, 4, 9, 18, tzinfo=IST)
    candles = view.candles("RELIANCE", "5minute", now)
    assert candles.empty


def test_stock_view_includes_only_candles_closed_by_now(tmp_path):
    write_candles(tmp_path / "5minute")
    view = StockView(tmp_path)

    first_closed = view.candles(
        "RELIANCE",
        "5minute",
        datetime(2027, 1, 4, 9, 20, tzinfo=IST),
    )
    both_closed = view.candles(
        "RELIANCE",
        "5minute",
        datetime(2027, 1, 4, 9, 25, tzinfo=IST),
    )

    assert len(first_closed) == 1
    assert len(both_closed) == 2


def test_stock_view_hides_entire_future_day(tmp_path):
    write_candles(tmp_path / "5minute")
    view = StockView(tmp_path)
    now = datetime(2027, 1, 3, 15, 30, tzinfo=IST)
    assert view.candles("RELIANCE", "5minute", now).empty


def test_stock_view_exposes_daily_candle_only_after_market_close(tmp_path):
    folder = tmp_path / "day"
    folder.mkdir()
    pd.DataFrame(
        [
            {
                "date": pd.Timestamp("2027-01-04 00:00:00", tz=IST),
                "open": 100,
                "high": 105,
                "low": 99,
                "close": 104,
                "volume": 10000,
            }
        ]
    ).to_parquet(folder / "RELIANCE.parquet", index=False)
    view = StockView(tmp_path)

    before_close = view.candles(
        "RELIANCE",
        "day",
        datetime(2027, 1, 4, 15, 39, tzinfo=IST),
    )
    at_close = view.candles(
        "RELIANCE",
        "day",
        datetime(2027, 1, 4, 15, 40, tzinfo=IST),
    )

    assert before_close.empty
    assert len(at_close) == 1


def test_stock_view_ignores_index_candles_starting_at_1515(tmp_path):
    folder = tmp_path / "5minute"
    folder.mkdir()
    data = []
    for minute in (10, 15, 20):
        data.append(
            {
                "date": pd.Timestamp(
                    f"2027-01-04 15:{minute:02d}:00",
                    tz=IST,
                ),
                "open": 100,
                "high": 101,
                "low": 99,
                "close": 100,
                "volume": 1000,
            }
        )
    pd.DataFrame(data).to_parquet(folder / "NIFTY 50.parquet", index=False)
    view = StockView(tmp_path)

    candles = view.candles(
        "NIFTY 50",
        "5minute",
        datetime(2027, 1, 4, 15, 30, tzinfo=IST),
    )

    assert list(candles["date"].dt.strftime("%H:%M")) == ["15:10"]


def test_stock_view_rejects_unsafe_symbol(tmp_path):
    view = StockView(tmp_path)
    with pytest.raises(ValueError):
        view.candles("../secret", "5minute", datetime.now(IST))


def test_stock_view_loads_once_preserves_order_and_isolates_mutations(tmp_path, monkeypatch):
    folder = tmp_path / "5minute"
    write_candles(folder)
    path = folder / "RELIANCE.parquet"
    original = pd.read_parquet(path).iloc[::-1]
    original.to_parquet(path, index=False)
    reads = []
    read_parquet = pd.read_parquet

    def counted_read(*args, **kwargs):
        reads.append(args[0])
        return read_parquet(*args, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", counted_read)
    view = StockView(tmp_path)
    first = view.candles("RELIANCE", "5minute", datetime(2027, 1, 4, 9, 20, tzinfo=IST))
    expected = original.loc[original["date"] + pd.Timedelta(minutes=5) <= pd.Timestamp("2027-01-04 09:20", tz=IST)]
    pd.testing.assert_frame_equal(first, expected.reset_index(drop=True).set_axis([1]))
    first.loc[:, "close"] = -1
    result = view.candles("RELIANCE", "5minute", datetime(2027, 1, 4, 9, 25, tzinfo=IST))
    pd.testing.assert_frame_equal(result, original.reset_index(drop=True))
    assert len(reads) == 1


def test_stock_view_isolates_mutable_object_columns(tmp_path):
    folder = tmp_path / "5minute"
    write_candles(folder)
    path = folder / "RELIANCE.parquet"
    frame = pd.read_parquet(path)
    frame["tags"] = [["original"], ["other"]]
    frame.to_parquet(path, index=False)
    view = StockView(tmp_path)
    now = datetime(2027, 1, 4, 9, 25, tzinfo=IST)
    first = view.candles("RELIANCE", "5minute", now)
    first.at[0, "tags"][0] = "changed"
    assert view.candles("RELIANCE", "5minute", now).at[0, "tags"][0] == "original"


def test_stock_view_limit_returns_only_the_latest_closed_candles(tmp_path):
    folder = tmp_path / "5minute"
    folder.mkdir()
    dates = pd.date_range("2026-12-28 09:15", periods=10, freq="5min", tz="Asia/Kolkata")
    pd.DataFrame({"date": dates, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0,
                  "volume": range(10)}).to_parquet(folder / "INFY.parquet")
    view = StockView(tmp_path)
    now = dates[6].to_pydatetime()
    everything = view.candles("INFY", "5minute", now)
    pd.testing.assert_frame_equal(view.candles("INFY", "5minute", now, limit=3), everything.tail(3))
    pd.testing.assert_frame_equal(view.candles("INFY", "5minute", now, limit=99), everything)
