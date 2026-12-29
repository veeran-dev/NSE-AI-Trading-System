# Trader foundation

This module contains the Session 1 foundation:

- `config.py` loads and validates runtime configuration.
- `clock.py` provides an Asia/Kolkata clock for real and backtest use.
- `data/stock_view.py` reads intraday candles only after their close, daily candles from 15:40 IST, and excludes index candles starting at 15:15.
- `indicators.py` calculates EMA, Wilder ATR/ADX, prior-day relative volume, and rolling percentile flags.
- `regime.py` classifies daily market/stock regimes and maps supported pairs to a strategy choice.
- `risk.py` sizes long/short entries with `Decimal` and checks settings-backed account limits without network or AI calls.
- `brokers/` defines broker and strategy protocols plus an in-memory simulated broker with conservative next-candle fills and configurable charges.
- `engine.py` runs a sequential backtest loop, asks a caller-supplied risk checker before entries, blocks intraday entries from 14:30, and squares off intraday positions at 15:00.
- `migrations/` contains the Alembic schema migration.

Session 1 does not place broker orders or load a Kite session.

The regime mapper defaults falling/falling markets to no trade. Intraday shorts
remain disabled until a separate short-selling policy is approved.
The simulated broker requires an explicit cost schedule; populate it only with
verified current rates before using results for decisions.
Broker and engine state are currently in memory; PostgreSQL persistence and
journaling remain to be integrated before paper trading.
