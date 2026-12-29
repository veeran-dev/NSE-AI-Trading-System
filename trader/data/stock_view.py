from datetime import datetime
from copy import deepcopy
from pathlib import Path
import re
from typing import Optional, Union

import pandas as pd
import numpy as np

from trader.clock import IST


SYMBOL_PATTERN = re.compile(r"^[A-Z][A-Z0-9&._ -]{0,19}$")
INDEX_SYMBOLS = {"NIFTY 50", "INDIA VIX"}
INTERVAL_MINUTES = {
    "minute": 1,
    "3minute": 3,
    "5minute": 5,
    "10minute": 10,
    "15minute": 15,
    "30minute": 30,
    "60minute": 60,
}


class StockView:
    def __init__(self, data_root: Union[str, Path]):
        self.data_root = Path(data_root)
        self._cache = {}

    def candles(
        self,
        symbol: str,
        interval: str,
        now: datetime,
        limit: Optional[int] = None,
    ) -> pd.DataFrame:
        """Closed candles as of now. With limit, only the latest ones (much faster)."""
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise ValueError("limit must be a positive integer")
        if not SYMBOL_PATTERN.fullmatch(symbol):
            raise ValueError("symbol must be a safe uppercase instrument symbol")
        if interval not in INTERVAL_MINUTES and interval != "day":
            raise ValueError("unsupported candle interval")

        path = self.data_root / interval / f"{symbol}.parquet"
        if not path.exists():
            return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume"])

        key = (symbol, interval)
        if key not in self._cache:
            frame = pd.read_parquet(path)
            required = {"date", "open", "high", "low", "close", "volume"}
            missing = required.difference(frame.columns)
            if missing:
                raise ValueError(f"candles missing required columns: {sorted(missing)}")

            dates = pd.to_datetime(frame["date"], utc=True)
            if interval == "day":
                local_dates = dates.dt.tz_convert(IST).dt.normalize()
                closed_at = local_dates + pd.Timedelta(hours=15, minutes=40)
            else:
                closed_at = dates + pd.Timedelta(minutes=INTERVAL_MINUTES[interval])
            valid = closed_at.notna()
            if interval != "day" and symbol in INDEX_SYMBOLS:
                local_starts = dates.dt.tz_convert(IST)
                valid &= local_starts.dt.time < pd.Timestamp("15:15").time()
            positions = np.flatnonzero(valid.to_numpy())
            times = pd.DatetimeIndex(closed_at.iloc[positions])
            order = np.argsort(times.asi8, kind="stable")
            self._cache[key] = (frame, times.take(order), positions[order])

        frame, times, positions = self._cache[key]
        cutoff = pd.Timestamp(now)
        if cutoff.tz is None:
            cutoff = cutoff.tz_localize(IST)
        cutoff = cutoff.tz_convert("UTC")
        count = times.searchsorted(cutoff, side="right")
        first = 0 if limit is None else max(0, count - limit)
        result = frame.iloc[np.sort(positions[first:count])].copy()
        for column in result.select_dtypes(include=["object"]).columns:
            result[column] = result[column].map(deepcopy)
        return result
