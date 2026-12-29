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
## Session 4: accounting and storage

- `costs.py` loads the dated intraday and delivery rates from `config/zerodha_costs.json`.
  An entry is charged by its order's product. If the position is then held for a
  different time, the exit fill carries the correction in `charge_adjustment`.
- `portfolio.py` tracks capital, daily loss, open and pending risk, and trade results.
  `RiskGate` passes every signal through `check_risk`. Risk is sized on the capital at
  the start of the day.
- `store.py` writes one run to PostgreSQL. In paper mode an order is committed before
  the broker sees it; in a backtest each trading day is one transaction.
- `backtest.py` connects these parts for one backtest.
- `sectors.py` loads each stock's sector from `config/sectors.csv`.

In `daily_pnl`, `realised` is before charges, `costs` holds every charge booked that
day, and `closing_capital` = starting capital + all realised - all costs + unrealised.

All unfilled entry orders expire at the end of the day, as Kite day orders do.

Database tests need a server and are skipped without one:

```
docker compose up -d db
TEST_DATABASE_URL=postgresql+psycopg://trader:YOUR_PASSWORD@localhost:5432/postgres pytest
```

Not implemented yet: selling half at 1R, trailing stops, and time-based swing exits.
Every trade currently ends at its stop, its target or the square-off.
