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


def test_stock_view_hides_future_candles(tmp_path):
    write_candles(tmp_path / "5minute")
    view = StockView(tmp_path)
    now = datetime(2027, 1, 4, 9, 18, tzinfo=IST)
    candles = view.candles("RELIANCE", "5minute", now)
    assert len(candles) == 1


def test_stock_view_hides_entire_future_day(tmp_path):
    write_candles(tmp_path / "5minute")
    view = StockView(tmp_path)
    now = datetime(2027, 1, 3, 15, 30, tzinfo=IST)
    assert view.candles("RELIANCE", "5minute", now).empty


def test_stock_view_rejects_unsafe_symbol(tmp_path):
    view = StockView(tmp_path)
    with pytest.raises(ValueError):
        view.candles("../secret", "5minute", datetime.now(IST))
