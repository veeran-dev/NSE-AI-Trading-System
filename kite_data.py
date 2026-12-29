"""
Phase 1: download 5 years of NSE candles from Kite Connect.

    pip install kiteconnect pandas pyarrow

    python kite_data.py login                   # once every trading day
    python kite_data.py download --only RELIANCE,INFY   # small trial first
    python kite_data.py download                # all F&O stocks + NIFTY 50 + INDIA VIX
    python kite_data.py check                   # data quality report

Set KITE_API_KEY and KITE_API_SECRET as environment variables, or type them
when asked. This script only reads data. It contains no order code.

Output: data/<interval>/<SYMBOL>.parquet with date, open, high, low, close, volume.
Run "download" again at any time: it resumes, and fetches only new days.
"""
import argparse
import getpass
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pandas as pd
import requests
from kiteconnect import KiteConnect
from kiteconnect import exceptions as kex

IST = timezone(timedelta(hours=5, minutes=30))
DATA = Path("data")
SESSION = Path("kite_session.json")
INDICES = ["NIFTY 50", "INDIA VIX"]
BENCHMARK = "NIFTY 50"
FNO_SESSION_CHANGE_DATE = date(2026, 8, 3)
FNO_5MINUTE_CANDLES_BEFORE_CHANGE = 75
FNO_5MINUTE_CANDLES_AFTER_CHANGE = 72

# Most days Kite returns in one request, per interval.
MAX_DAYS = {"minute": 60, "3minute": 100, "5minute": 100, "10minute": 100,
            "15minute": 200, "30minute": 200, "60minute": 400, "day": 2000}
MIN_GAP = 0.36  # seconds between requests; Kite allows 3 per second
COLUMNS = ["date", "open", "high", "low", "close", "volume"]


# ---------- login ----------

def login():
    key = os.environ.get("KITE_API_KEY") or input("API key: ").strip()
    secret = os.environ.get("KITE_API_SECRET") or getpass.getpass("API secret (hidden): ").strip()
    kite = KiteConnect(api_key=key)
    print("\n1. Open this link and log in:\n  ", kite.login_url())
    print("2. The browser then goes to your redirect URL. Copy that whole address.")
    pasted = input("3. Paste it here: ").strip()
    token = parse_qs(urlparse(pasted).query).get("request_token", [pasted])[0]
    access = kite.generate_session(token, api_secret=secret)["access_token"]
    # Owner-only file: anyone holding this token can act on the account today.
    fd = os.open(SESSION, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"api_key": key, "access_token": access}, f)
    print("Logged in. Do not share or commit", SESSION)


def connect():
    if not SESSION.exists():
        sys.exit("Not logged in. Run: python kite_data.py login")
    s = json.loads(SESSION.read_text())
    kite = KiteConnect(api_key=s["api_key"], timeout=30)
    kite.set_access_token(s["access_token"])
    return kite


# ---------- download ----------

class Fetcher:
    def __init__(self, kite, gap=MIN_GAP):
        self.kite, self.gap, self.last = kite, gap, 0.0

    def call(self, fn, *args, tries=5):
        for attempt in range(1, tries + 1):
            time.sleep(max(0.0, self.last + self.gap - time.monotonic()))
            self.last = time.monotonic()
            try:
                return fn(*args)
            except (kex.NetworkException, kex.DataException, kex.GeneralException,
                    requests.RequestException):
                if attempt == tries:
                    raise
                time.sleep(self.gap * 2 ** attempt)

    def candles(self, token, start, end, interval):
        """All candles from start to end (dates, both included)."""
        rows, day = [], start
        while day <= end:
            stop = min(day + timedelta(days=MAX_DAYS[interval] - 1), end)
            rows += self.call(self.kite.historical_data, token,
                              datetime(day.year, day.month, day.day),
                              datetime(stop.year, stop.month, stop.day, 23, 59, 59), interval)
            day = stop + timedelta(days=1)
        df = pd.DataFrame(rows, columns=COLUMNS)
        df["date"] = pd.to_datetime(df["date"], utc=True).dt.tz_convert("Asia/Kolkata")
        return df.drop_duplicates("date").sort_values("date", ignore_index=True)


def last_complete_day(now=None):
    """Today counts only after 4 PM, so half-formed candles are never saved."""
    now = now or datetime.now(IST)
    return now.date() if now.hour >= 16 else now.date() - timedelta(days=1)


def save(df, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    df.to_parquet(tmp, index=False)
    tmp.replace(path)  # a crash never leaves a half-written file


def update(fetcher, token, path, start, end, interval):
    """Returns (rows added, note)."""
    if not path.exists():
        df = fetcher.candles(token, start, end, interval)
        if len(df):
            save(df, path)
        return len(df), "new" if len(df) else "NO DATA"

    old = pd.read_parquet(path)
    last = old["date"].iloc[-1].date()
    if last >= end:
        return 0, "up to date"
    # Fetch the last saved day again. If its prices changed, a split or bonus
    # re-adjusted the history, so the old file no longer matches the new candles.
    new = fetcher.candles(token, last, end, interval)
    both = old.merge(new, on="date", suffixes=("_old", "_new"))
    if len(both) and ((both.close_new / both.close_old - 1).abs() > 0.005).any():
        first = min(start, old["date"].iloc[0].date())
        full = fetcher.candles(token, first, end, interval)
        save(full, path)
        return len(full), "prices re-adjusted, downloaded again"
    df = pd.concat([old, new]).drop_duplicates("date", keep="last").sort_values("date")
    save(df, path)
    return len(df) - len(old), "updated"


def universe(fetcher, only=None):
    """{symbol: token}: indices, plus stocks that have futures today."""
    tokens = {r["tradingsymbol"]: r["instrument_token"]
              for r in fetcher.call(fetcher.kite.instruments, "NSE")
              if r["segment"] == "INDICES" or r["instrument_type"] == "EQ"}
    if only:
        names = [s.strip().upper() for s in only.split(",") if s.strip()]
    else:
        names = sorted({r["name"] for r in fetcher.call(fetcher.kite.instruments, "NFO")
                        if r["segment"] == "NFO-FUT"})
    wanted = INDICES + [n for n in names if n not in INDICES]
    missing = [n for n in wanted if n not in tokens]
    if missing:  # index futures such as BANKNIFTY land here, which is expected
        print("Not an NSE stock, skipped:", ", ".join(missing))
    return {n: tokens[n] for n in wanted if n in tokens}


def download(args):
    fetcher = Fetcher(connect())
    end = last_complete_day()
    start = end - timedelta(days=round(365.25 * args.years))
    intervals = [i.strip() for i in args.intervals.split(",")]
    bad = [i for i in intervals if i not in MAX_DAYS]
    if bad:
        sys.exit(f"Unknown interval {bad}. Choose from {list(MAX_DAYS)}")
    failed = []
    try:
        stocks = universe(fetcher, args.only)
        print(f"{len(stocks)} symbols, {start} to {end}, {intervals}")
        for interval in intervals:
            for n, (symbol, token) in enumerate(stocks.items(), 1):
                path = DATA / interval / f"{symbol}.parquet"
                try:
                    rows, note = update(fetcher, token, path, start, end, interval)
                    print(f"[{interval} {n}/{len(stocks)}] {symbol}: {rows} rows, {note}", flush=True)
                except (kex.TokenException, kex.PermissionException):
                    raise
                except Exception as e:
                    failed.append(symbol)
                    print(f"[{interval} {n}/{len(stocks)}] {symbol}: FAILED, {e}", flush=True)
    except kex.TokenException:
        sys.exit("Login expired. Run login, then download again. It resumes.")
    except kex.PermissionException as e:
        sys.exit(f"Kite refused: {e}. Historical data needs the paid Connect plan.")
    if failed:
        sys.exit(f"Failed: {', '.join(sorted(set(failed)))}. Run download again to retry.")
    print("Done. Next: python kite_data.py check")


# ---------- check ----------

def expected_5minute_stock_candles(day):
    """Full-day F&O equity candle count under the applicable session."""
    if day >= FNO_SESSION_CHANGE_DATE:
        return FNO_5MINUTE_CANDLES_AFTER_CHANGE
    return FNO_5MINUTE_CANDLES_BEFORE_CHANGE


def problems(df, bench, interval, symbol=None):
    out = []
    price = df[["open", "high", "low", "close"]]
    n = int(((price <= 0).any(axis=1) | (df.high < price.max(axis=1))
             | (df.low > price.min(axis=1))).sum())
    if n:
        out.append(("bad_ohlc", n, ""))
    if df["date"].duplicated().any():
        out.append(("duplicates", int(df["date"].duplicated().sum()), ""))

    count = df.groupby(df["date"].dt.date).size()
    if bench is not None:
        expected = bench.groupby(bench["date"].dt.date).size()
        expected = expected[expected.index >= count.index[0]]  # newer listings start later
        have = count.reindex(expected.index, fill_value=0)
        gone = have[have == 0]
        if len(gone):
            out.append(("missing_days", len(gone), ", ".join(map(str, gone.index[:5]))))
        if interval != "day":
            if interval == "5minute" and symbol not in INDICES:
                expected = pd.Series(
                    {
                        day: min(benchmark_count, expected_5minute_stock_candles(day))
                        for day, benchmark_count in expected.items()
                    }
                )
            short = have[(have > 0) & (have < 0.9 * expected)]
            if len(short):
                out.append(("short_days", len(short), ", ".join(map(str, short.index[:5]))))

    day = df.groupby(df["date"].dt.date).agg(open=("open", "first"), close=("close", "last"))
    gap = day.open / day.close.shift() - 1
    big = gap[gap.abs() > 0.2]
    if len(big):
        out.append(("gap_over_20pct", len(big),
                    ", ".join(f"{d} {g:+.0%}" for d, g in big.head(5).items())))
    return out


def check(_args):
    report, files = [], 0
    for folder in sorted(p for p in DATA.glob("*") if p.is_dir()):
        b = folder / f"{BENCHMARK}.parquet"
        bench = pd.read_parquet(b) if b.exists() else None
        if bench is None:
            print(f"{folder.name}: no {BENCHMARK} file, so missing days cannot be checked")
        for path in sorted(folder.glob("*.parquet")):
            files += 1
            for kind, n, detail in problems(
                pd.read_parquet(path), bench, folder.name, symbol=path.stem
            ):
                if path.stem == "INDIA VIX" and kind == "gap_over_20pct":
                    continue  # normal for a volatility index
                report.append((folder.name, path.stem, kind, n, detail))
    if not files:
        sys.exit("No data yet. Run download first.")
    out = pd.DataFrame(report, columns=["interval", "symbol", "problem", "count", "examples"])
    out.to_csv("data_report.csv", index=False)
    print(f"{files} files checked, {out[['interval', 'symbol']].drop_duplicates().shape[0]} with something to look at")
    if len(out):
        print(out.groupby(["interval", "problem"]).size().to_string())
        print("Details: data_report.csv")


def main():
    p = argparse.ArgumentParser(description="Kite historical data for NSE")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    d = sub.add_parser("download")
    d.add_argument("--years", type=float, default=5)
    d.add_argument("--intervals", default="day,5minute")
    d.add_argument("--only", help="comma separated symbols, e.g. RELIANCE,INFY")
    sub.add_parser("check")
    args = p.parse_args()
    {"login": lambda a: login(), "download": download, "check": check}[args.cmd](args)


if __name__ == "__main__":
    main()
