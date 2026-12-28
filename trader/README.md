# Trader foundation

This module contains the Session 1 foundation:

- `config.py` loads and validates runtime configuration.
- `clock.py` provides an Asia/Kolkata clock for real and backtest use.
- `data/stock_view.py` reads closed Parquet candles only up to the supplied cut-off time.
- `migrations/` contains the Alembic schema migration.

Session 1 does not place broker orders or load a Kite session.
