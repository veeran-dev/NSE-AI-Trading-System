"""Tests for kite_data.py using a fake Kite account. No login or network needed."""
import argparse
import json
import os
from datetime import date, datetime, timedelta

import pandas as pd
import pytest
from kiteconnect import exceptions as kex

import kite_data as k

END = date(2026, 12, 18)
NEW_FNO_CLOSE_DATE = date(2026, 8, 3)
TOKENS = {"NIFTY 50": 1, "INDIA VIX": 2, "INFY": 3, "M&M": 4, "NOFUT": 5}


class FakeKite:
    def __init__(self):
        self.calls = 0
        self.fail_every = 0          # raise a network error on every nth call
        self.expired = False
        self.holiday = {}            # token -> day with no data
        self.price = {}              # token -> price

    def instruments(self, exchange):
        if exchange == "NSE":
            return [{"tradingsymbol": s, "instrument_token": t, "instrument_type": "EQ",
                     "segment": "INDICES" if t < 3 else "NSE"} for s, t in TOKENS.items()]
        return [{"name": n, "segment": "NFO-FUT"} for n in ("INFY", "M&M", "BANKNIFTY", "INFY")]

    def historical_data(self, token, start, end, interval):
        self.calls += 1
        if self.expired:
            raise kex.TokenException("expired")
        if self.fail_every and self.calls % self.fail_every == 0:
            raise kex.NetworkException("too many requests")
        assert (end.date() - start.date()).days + 1 <= k.MAX_DAYS[interval]
        rows, day, p = [], start.date(), self.price.get(token, 100.0)
        while day <= end.date():
            if day.weekday() < 5 and self.holiday.get(token) != day:
                first = datetime(day.year, day.month, day.day, tzinfo=k.IST)
                if interval != "day":
                    first += timedelta(hours=9, minutes=15)
                if interval == "day":
                    candle_count = 1
                elif token >= 3 and day >= NEW_FNO_CLOSE_DATE:
                    candle_count = 72
                else:
                    candle_count = 75
                for i in range(candle_count):
                    rows.append({"date": first + timedelta(minutes=5 * i), "open": p,
                                 "high": p + 1, "low": p - 1, "close": p, "volume": 10})
            day += timedelta(days=1)
        return rows


@pytest.fixture
def kite(tmp_path, monkeypatch):
    fake = FakeKite()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(k, "connect", lambda: fake)
    monkeypatch.setattr(k.Fetcher.__init__, "__defaults__", (0.0,))
    monkeypatch.setattr(k, "last_complete_day", lambda now=None: END)
    return fake


def args(**kw):
    return argparse.Namespace(**{"years": 0.5, "intervals": "day,5minute", "only": "INFY", **kw})


def read(symbol, interval="5minute"):
    return pd.read_parquet(k.DATA / interval / f"{symbol}.parquet")


def test_today_counts_only_after_4pm():
    assert k.last_complete_day(datetime(2026, 12, 28, 15, 59, tzinfo=k.IST)) == date(2026, 12, 27)
    assert k.last_complete_day(datetime(2026, 12, 28, 16, 0, tzinfo=k.IST)) == date(2026, 12, 28)


def test_download_joins_chunks_without_gaps_or_repeats(kite):
    k.download(args())
    df = read("INFY")
    days = pd.bdate_range(END - timedelta(days=round(365.25 * 0.5)), END)
    expected = sum(72 if day.date() >= NEW_FNO_CLOSE_DATE else 75 for day in days)
    assert len(df) == expected
    assert df["date"].is_unique and df["date"].is_monotonic_increasing
    assert str(df["date"].dt.tz) == "Asia/Kolkata"
    assert list(df.columns) == k.COLUMNS


def test_fno_full_day_candle_count_changes_on_effective_date():
    before = date(2026, 7, 31)
    effective = date(2026, 8, 3)

    assert k.expected_5minute_stock_candles(before) == 75
    assert k.expected_5minute_stock_candles(effective) == 72


def test_check_uses_75_stock_candles_before_the_change_date():
    day = date(2026, 7, 31)
    start = datetime(day.year, day.month, day.day, 9, 15, tzinfo=k.IST)
    stock = pd.DataFrame(
        {
            "date": pd.date_range(start, periods=75, freq="5min"),
            "open": [100.0] * 75,
            "high": [101.0] * 75,
            "low": [99.0] * 75,
            "close": [100.0] * 75,
            "volume": [1000] * 75,
        }
    )
    benchmark = stock.copy()

    assert k.problems(stock, benchmark, "5minute", symbol="INFY") == []


def test_check_accepts_72_candles_as_a_full_fno_day():
    day = date(2026, 12, 18)
    start = datetime(day.year, day.month, day.day, 9, 15, tzinfo=k.IST)
    stock = pd.DataFrame(
        {
            "date": pd.date_range(start, periods=72, freq="5min"),
            "open": [100.0] * 72,
            "high": [101.0] * 72,
            "low": [99.0] * 72,
            "close": [100.0] * 72,
            "volume": [1000] * 72,
        }
    )
    benchmark = pd.DataFrame(
        {
            "date": pd.date_range(start, periods=75, freq="5min"),
            "open": [100.0] * 75,
            "high": [101.0] * 75,
            "low": [99.0] * 75,
            "close": [100.0] * 75,
            "volume": [1000] * 75,
        }
    )

    assert k.problems(stock, benchmark, "5minute", symbol="INFY") == []


def test_default_universe_is_futures_stocks_plus_indices(kite):
    assert set(k.universe(k.Fetcher(kite))) == {"NIFTY 50", "INDIA VIX", "INFY", "M&M"}


def test_network_errors_are_retried(kite):
    kite.fail_every = 3
    k.download(args())
    assert len(read("INFY", "day"))


def test_second_run_adds_only_new_days(kite, monkeypatch):
    k.download(args())
    before = len(read("INFY"))
    calls = kite.calls
    k.download(args())
    assert kite.calls == calls                       # already up to date
    monkeypatch.setattr(k, "last_complete_day", lambda now=None: date(2026, 12, 21))
    k.download(args())
    assert len(read("INFY")) == before + 72


def test_split_triggers_full_download(kite, monkeypatch):
    k.download(args())
    kite.price[TOKENS["INFY"]] = 50.0                # 1:1 bonus halves past prices
    monkeypatch.setattr(k, "last_complete_day", lambda now=None: date(2026, 12, 21))
    k.download(args())
    assert set(read("INFY")["close"]) == {50.0}


def test_expired_login_stops_with_a_clear_message(kite):
    kite.expired = True
    with pytest.raises(SystemExit, match="Login expired"):
        k.download(args())


def test_check_is_clean_on_good_data(kite):
    k.download(args())
    k.check(None)
    assert pd.read_csv("data_report.csv").empty


def test_check_finds_a_missing_day(kite):
    kite.holiday[TOKENS["INFY"]] = date(2026, 11, 10)
    k.download(args())
    k.check(None)
    report = pd.read_csv("data_report.csv")
    assert set(report["problem"]) == {"missing_days"}
    assert set(report["symbol"]) == {"INFY"}
    assert set(report["examples"]) == {"2026-11-10"}


def test_check_finds_bad_prices_gaps_and_short_days(kite):
    k.download(args(intervals="5minute"))
    path = k.DATA / "5minute" / "INFY.parquet"
    df = pd.read_parquet(path)
    df.loc[0, "high"] = df.loc[0, "close"] - 5
    last = df["date"].dt.date == END
    df.loc[last, ["open", "high", "low", "close"]] *= 2
    df = df.drop(df.index[last][30:])
    df.to_parquet(path, index=False)
    k.check(None)
    assert set(pd.read_csv("data_report.csv")["problem"]) == {"bad_ohlc", "gap_over_20pct", "short_days"}


def test_login_saves_a_private_session_file(tmp_path, monkeypatch):
    class Login:
        def __init__(self, api_key):
            pass

        def login_url(self):
            return "https://example.invalid"

        def generate_session(self, token, api_secret):
            assert (token, api_secret) == ("abc", "secret")
            return {"access_token": "xyz"}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KITE_API_KEY", "key")
    monkeypatch.setenv("KITE_API_SECRET", "secret")
    monkeypatch.setattr(k, "KiteConnect", Login)
    monkeypatch.setattr("builtins.input", lambda _: "https://127.0.0.1/?status=success&request_token=abc")
    k.login()
    saved = json.loads(k.SESSION.read_text())
    assert saved == {"api_key": "key", "access_token": "xyz"}      # the secret is not stored
    if os.name == "posix":
        assert k.SESSION.stat().st_mode & 0o077 == 0
