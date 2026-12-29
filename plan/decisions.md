# Implementation decisions

These decisions are authoritative where they differ from `README.md`. The README
is intentionally left unchanged.

1. **F&O session change:** Starting 2026-08-03, continuous trading in F&O stocks
   ends at 15:15. The last 5-minute candle starts at 15:10, giving 72 such
   candles per full trading day. Before that effective date, there are 75.
   A 72-candle day on or after the effective date is not missing or short data.
2. **Intraday square-off:** Close every intraday position at 15:00 in every
   mode, including backtests. Do not allow a new intraday entry at or after
   14:30. Index candles starting at 15:15 or later are outside continuous
   trading and must not be exposed to strategy code.
3. **Candle availability:** Parquet candle timestamps are candle start times.
   Expose an intraday candle only when `start + interval <= now`. Expose a
   daily candle only from 15:40 IST on its trading date.
4. **Git ignore scope:** Ignore downloaded data only at the repository root via
   `/data/`; do not ignore the Python package `trader/data/`. Commit
   `trader/data/`, `kite_data.py`, and `tests/test_kite_data.py`.
5. **Build and test context:** Exclude `.env`, `kite_session.json`, `.git`,
   `/data`, and `.venv` from Docker build context. Configure pytest with
   `pythonpath = .`.

## Application notes

- For the 5-minute history checker, expect the smaller of the benchmark count
  and 75 stock candles before 2026-08-03 or 72 from that date onward.
- StockView applies close-time cutoffs. For index symbols, it additionally
  ignores intraday candles whose start time is 15:15 or later.
- Backtest and paper engine time is derived from each candle timestamp; the
  intraday square-off is performed at the 15:00 candle open, before processing
  that candle's later high/low movement. If no such candle exists, close at the
  symbol's final candle close and cancel any unfilled intraday entry.
- The downloaded Parquet files remain unchanged by read-time filtering.
