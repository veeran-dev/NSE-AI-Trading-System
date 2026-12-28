# Trader foundation

This module contains the Session 1 foundation:

- `config.py` loads and validates runtime configuration.
- `clock.py` provides an Asia/Kolkata clock for real and backtest use.
- `data/stock_view.py` reads closed Parquet candles only up to the supplied cut-off time.
- `indicators.py` calculates EMA, Wilder ATR/ADX, prior-day relative volume, and rolling percentile flags.
- `regime.py` classifies daily market/stock regimes and maps supported pairs to a strategy choice.
- `risk.py` sizes long/short entries with `Decimal` and checks settings-backed account limits without network or AI calls.
- `migrations/` contains the Alembic schema migration.

Session 1 does not place broker orders or load a Kite session.

The regime mapper defaults falling/falling markets to no trade. Intraday shorts
remain disabled until a separate short-selling policy is approved.
