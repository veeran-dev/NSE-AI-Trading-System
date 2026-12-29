# AEGIS Implementation Plan

## Purpose

Build the NSE AI trading system from the specification in `README.md` without changing that file. The sequence below follows the repository roadmap, build order, and test-first sessions. Implementation decisions that override the README are recorded in [decisions.md](./decisions.md).

## Current state

- Phase 1 is in progress.
- `kite_data.py` is committed with offline regression tests for date cutoffs, resume/update behavior, corporate-action re-downloads, and data-quality checks.
- Historical Parquet data is present (440 files). The current check reports short sessions, OHLC anomalies, large gaps, and one instrument with missing days; Phase 1 is not accepted until these are reviewed and explained.
- Session 1 foundation is implemented: configuration, Asia/Kolkata clock, Parquet `StockView`, Docker setup, and the initial Alembic schema.
- `StockView` now filters by candle close time, so strategies cannot see unfinished intraday or daily candles.
- Session timing and candle-count behavior follow [decisions.md](./decisions.md), including 72/75 5-minute equity candles, index cutoff, daily availability at 15:40, and 15:00 square-off.
- Session 2 indicators and regime mapping are implemented and unit-tested; comparison against an independent charting source remains pending validated historical data.
- The Decimal-based risk module is implemented with settings loading and focused pass/block tests.
- The in-memory simulated broker and sequential backtest loop are implemented with conservative fills.
- Entry-candle stops are checked immediately, with no entry-candle target fill. Intraday positions and unfilled entries are closed or cancelled on the symbol's last available candle of the day when necessary.
- `StockView` caches each existing Parquet file and uses a close-time binary search; returned data is copied. A local 50-call warm INFY 5-minute comparison measured 10.515 ms/call before and 4.082 ms/call after, with equal results.
- Stock 5-minute data checks cap expected counts at the benchmark count on short sessions.
- `StockView.candles(..., limit=N)` returns only the latest N closed candles; strategies should always pass it.
- Session 4 is implemented. `trader/backtest.py` runs a backtest and saves the run, signals, risk checks, orders, fills, positions, journal and daily P&L to PostgreSQL.
- Unfilled entry orders now count toward risk, position and sector limits automatically (`trader/portfolio.py`).
- Dated Zerodha intraday and delivery rates are in `config/zerodha_costs.json`.
- Before Session 5: accept Phase 1 data, and add `config/sectors.csv` (see `trader/sectors.py`).
- Live feed, paper operations, AI agents, dashboard, and real broker integration are not implemented yet.
- No code may place real orders until Phase 5 is explicitly approved.

## Rules that apply to every phase

1. Use Python 3.12, PostgreSQL 16, Parquet/DuckDB, and the folder structure from the README.
2. Write focused tests first for each module.
3. End each session with passing tests and a Git commit.
4. Use Decimal for stored and sent prices and money.
5. Use Asia/Kolkata for all application times.
6. Never change or weaken tests to make a session pass.
7. Keep secrets in `.env` or `kite_session.json`; never commit or print them.
8. `trader/risk.py`, `trader/execution.py`, and `trader/monitor.py` must never call an AI model.
9. Risk settings come from the database, not hard-coded code.
10. For a live deployment, confirm current Zerodha static-IP and API requirements before Phase 5.

## Phase 1 — Historical data

**Goal:** Obtain and validate five years of NSE candle data.

**Start with:**

1. Create the local environment and install the current Phase 1 dependencies.
2. Obtain the Zerodha paid Connect API key and secret.
3. Run `python kite_data.py login`.
4. Run `python kite_data.py download --only RELIANCE,INFY`.
5. Review the trial output, including all private-file handling.
6. Run `python kite_data.py download`.
7. Run `python kite_data.py check` and retain `data_report.csv`.

**Implementation scope:**

- Keep `kite_data.py` in scope as the existing data foundation.
- Verify resumable downloads and new-day-only updates.
- Verify full re-download behavior after split or bonus events.
- Save only closed days after 16:00 IST.
- Investigate every missing, short, gap, bad-OHLC, or duplicate record rather than silently excluding it.

**Exit criteria:**

- The two-stock trial completes.
- The full F&O universe, NIFTY 50, and INDIA VIX download completes.
- `check` is clean or every reported issue is explained and resolved.
- Five years of daily and 5-minute Parquet data are available.
- `.env`, `kite_session.json`, `data/`, and `data_report.csv` are excluded from Git.

**Stop condition:** Do not begin rules-backtest work until the data has a documented validation report.

## Phase 2 — Rules backtest

**Goal:** Build and prove a deterministic rules-only system before adding live processes or AI.

### Session 1 — Project foundation

**Start with:**

1. Create the README-specified folder structure.
2. Add Docker Compose, PostgreSQL 16, requirements, `.env.example`, and Dockerfile.
3. Create the Alembic migration for the complete supplied schema.
4. Implement validated configuration and Asia/Kolkata clock abstractions.
5. Implement the Parquet reader and `StockView`.

**Test first:**

- Future candles are unreadable through `StockView`.
- Database migrations apply and roll back cleanly.
- Configuration rejects missing or invalid values.
- Backtest and real clocks expose the same interface.
- Parquet reads are limited to valid rows and expected symbols.

**Exit:** A test proves that `StockView(candle.symbol, now)` cannot read a future candle.

### Session 2 — Indicators and regimes

**Start with:**

1. Implement EMA, ADX, ATR, relative volume, percentile inputs, and 5-minute candle views.
2. Implement NIFTY, sector, and stock regime classification.
3. Apply the documented volatile-first ordering.

**Test first:**

- Compare five-stock indicator values against an independent charting source.
- Verify volatile, rising, falling, and sideways classification edge cases.
- Verify that the first matching regime rule wins.

**Exit:** Unit formulas and all regime rules are covered by tests. Values must still be compared with a charting source on five stocks after Phase 1 data is available.

### Session 3 — Risk

**Start with:**

1. Implement `position_size` and limits from database settings.
2. Add strategy-specific risk, daily-loss accounting, open-position count, sector count, and position-value limits.
3. Implement target-to-stop, profit-to-cost, and approved/failed-risk records.

**Test first:**

- Every pass case and every blocking case for each limit.
- The README ₹250 / ₹246 / ₹200,000 example returns 250 shares.
- Three simultaneous proposals are counted atomically.
- Entry risk cannot bypass an approved `risk_check` for the same signal.
- Exit orders remain unblocked.

**Exit:** The risk suite has passing positive and negative tests for every enforced limit.

### Session 4 — Simulated broker and engine

**Start with:**

1. Implement the `Broker` and `Strategy` protocols.
2. Implement the pessimistic simulated fill model.
3. Implement the shared backtest/paper/live engine loop.
4. Implement run, position, order, fill, journal, and P&L persistence.
5. Configure the supplied dated intraday and delivery cost schedules, charge according to the actual holding period, and rerun every backtest at 0.05% and 0.10% slippage per side.
6. Connect pending entry orders to account risk, open-position, and sector limits.

**Test first:**

- Fill on the next candle, never the current one.
- Prefer stop before target if both are touched.
- Fill open gaps past stops at the open.
- Limit fills require a trade-through.
- A hand-calculated trade matches the expected rupees including all configured costs.
- Repeated engine runs do not duplicate fills or positions.
- Verify the supplied hand-calculated intraday and delivery charges, capped brokerage, once-per-stock/day DP charges, partial fills, and slippage.
- Verify all Session 4 records and idempotency against a real PostgreSQL database.

**Simulation-core exit:** A hand-calculated round trip matches to the rupee, with stop-first and gap behavior verified. Persistence is covered by `tests/test_store.py` against a real PostgreSQL database.

**Cost configuration, implemented in `config/zerodha_costs.json` (user supplied, checked 2026-12-29):**

| Charge | Intraday | Delivery |
|---|---|---|
| Brokerage per executed order | 0.03% of turnover, capped at Rs 20 | Rs 0 |
| STT buy / sell | 0% / 0.025% | 0.1% / 0.1% |
| NSE transaction fee | 0.00307% each side | 0.00307% each side |
| SEBI fee | 0.0001% each side | 0.0001% each side |
| Stamp duty | 0.003% buy only | 0.015% buy only |
| DP charge | Rs 0 | Rs 15.34 per stock per sell day, GST included |
| GST | 18% of brokerage, transaction fee and SEBI fee | Same |
| Slippage | 0.05% each side | 0.05% each side |

Use the signal horizon for pre-trade estimates and the actual holding period
for final charges. Count brokerage once per order even with partial fills, and
DP once per stock per sell day. Keep slippage separate from charges, include it
in profit-to-cost checks, and round only each order's total to Rs 0.01. For 250
shares bought at Rs 250 and sold at Rs 258 without slippage, the expected
buy/sell charges are Rs 26.34 / Rs 41.37 intraday and Rs 74.21 / Rs 82.25
delivery. Store the schedules and checked date in configuration, not code.

### Session 5 — Selection and backtests

**Start with:**

1. Implement the universe and movement filters.
2. Implement technical, regime-fit, and rules-only scoring.
3. Implement breakout, trend-following, mean-reversion, relative-strength, and short logic.
4. Implement 5-year backtesting and walk-forward reporting.
5. Implement win probability from closed trades only.

**Test first:**

- Filter and ranking edge cases.
- Survivor-bias prevention through `universe_periods`.
- Future-state isolation in every strategy.
- Stop and target semantics for long and short trades.
- Cost, slippage, and timestamp calculations.

**Exit:** One full 5-year backtest runs and at least one strategy is profitable after costs on unseen walk-forward periods.

**Phase gate:**

- Profitability is achieved after costs and walk-forward reporting.
- Large parameter exceptions are documented and rejected.
- The rules-only engine is reproducible with a code version and run ID.

## Phase 3 — Paper trading

**Goal:** Operate the rules-only system against live Kite prices with no real order submission.

### Session 6 — Live data and execution state

**Start with:**

1. Implement Kite WebSocket price ingestion and 5-minute candle construction.
2. Implement broker reconciliation and idempotent order IDs.
3. Implement execution, trailing stops, partial exits, and square-off.
4. Add position, stop, target, and fill reconciliation.

**Test first:**

- Five-minute candles match Kite after the close.
- Save `created` before any broker call.
- Unknown replies are resolved by broker order-tag lookup.
- A kill/restart mid-fill creates no duplicate or lost order.
- Entry fills place a stop immediately for the actual filled quantity.
- Target fills cancel or resize the stop.

**Exit:** Restart and reconciliation tests pass without duplicate or lost orders.

### Session 7 — Operations and run A

**Start with:**

1. Implement supervisor, one-minute heartbeat, Telegram alerts, and kill-switch behavior.
2. Implement daily P&L, journal entries, and evening reports.
3. Implement API and process health checks.
4. Start paper run A using technical and regime scores only.

**Paper-run protocol:**

- Log in to Kite before 08:10 each day.
- Feed the system live market prices only.
- Keep all broker orders simulated.
- Do not alter trades manually.
- Review morning plan and evening errors.

**Exit:**

- At least one month of paper trading passes without a manual operational fix.
- No wrong or duplicate order occurs.
- Restart, feed loss, and reconciliation behavior is observed.

**Phase gate:**

- 30 trading days and 60 closed trades in the final rules-only run.
- Net profit after costs.
- Maximum drawdown below 8%.
- Average profit per rupee risked is close to the walk-forward result.
- Last 20 trading days have no duplicate order, missed stop, or position mismatch.

## Phase 4 — AI and dashboard

**Goal:** Add constrained AI agents and prove whether they improve the rules-only system.

### Session 8 — LLM foundation and news

**Start with:**

1. Implement `LLMClient`, Pydantic answer models, prompt versioning, and `ai_calls`.
2. Implement stock cards and the news worker.
3. Implement score deduplication and 2-minute collection.
4. Implement the news dashboard and live updates.

**Test first:**

- Invalid, extra, and missing JSON fields are rejected.
- AI instructions inside supplied data cannot alter behavior.
- One retry occurs, then the call is stored as failed.
- News deduplicates exact stories by `content_hash`.
- The AI service can fail without blocking trader monitoring or exits.

**Exit:** Human review agrees with most of 100 sampled news scores.

### Session 9 — Analyst, debate, and review

**Start with:**

1. Implement analyst 20-stock filtering.
2. Implement bull, bear, judge, and 10-stock debate calls.
3. Implement review proposals and approval workflow.
4. Start paper run B with news, analyst, and debate.

**Test first:**

- Analyst cannot add stocks or change levels.
- Debate cannot approve a code-rejected trade.
- Review cannot exceed setting ranges or apply a change without approval.
- Automatic strategy risk decreases remain the only approved automatic lowering.
- Run A and run B share the same prices and run IDs are kept separate.

**Exit:** Run B beats run A after costs over the same days. If it does not, stop AI-assisted trading and continue with rules-only paper trading.

### Session 10 — API and dashboard

**Start with:**

1. Implement `/news`, `/watchlist`, `/rejected`, `/positions`, `/kill-switch`, `/changes/{id}/approve`, and `/live`.
2. Add login and VPN/SSH-only access.
3. Ensure all kill-switch and setting-change actions are auditable.

**Test first:**

- Unauthenticated requests are denied.
- Approval actions require an approver.
- Live WebSocket updates contain no secret values.
- Dashboard controls cannot bypass the kill switch or risk database constraints.

**Exit:** Dashboard and live controls operate safely on the local/VPN-only deployment.

## Phase 5 — Small live trading

**Goal:** Validate real broker behavior with one-share and small-capital operations.

**Start only after:**

- Phase 3 and Phase 4 phase gates are passed.
- The operator has personally approved live use.
- Zerodha static-IP and API requirements are confirmed.
- The kill switch is on.
- A Linux server is deployed with 2 CPUs, 4 GB RAM, and 50 GB disk.
- PostgreSQL, SSH, uptime monitoring, Telegram, and backups are operational.

### Phase 5.1 — Broker and static IP

1. Enable and test Kite broker placement behind a feature flag.
2. Verify login/2FA is performed daily before 08:10.
3. Test place, modify, cancel, entry, stop, target, and reconciliation.
4. Start with one-share orders.
5. Exercise kill switch and close-position operations.

**Exit:** A full one-share lifecycle works, and failures leave stops intact or block new entries.

### Phase 5.2 — Small live capital

1. Move only a small approved capital amount to the live run.
2. Compare slippage, fills, P&L, and missed trades with the paper run.
3. Keep every real trade in a separate live run.
4. Review results and only raise capital after sustained evidence.

**Exit:** Real slippage and results stay close to paper, with no reconciliation or safety incidents.

**Stop condition:** Do not increase risk or capital after a phase failure; investigate and require fresh evidence.

## Phase 6 — Live news trading

**Goal:** Separate sudden-news handling from the main stable trading pipeline.

**Start only after:** Main live trading is stable, reconciled, and within the small-live gate.

**Implementation scope:**

1. Add an isolated news ingestion and scoring pipeline.
2. Define news-exit criteria and test them with non-trading paper events first.
3. Require exchange/news-source terms and licensed feeds where necessary.
4. Monitor latency, duplicate suppression, API spend, and missed stories.

**Exit:** Sudden-news exits work without bypassing risk, while the main system remains stable.

## Daily and failure verification checklist

Before Phase 5 and throughout paper/live operation:

- Internet failure blocks entries and sends an alert.
- AI failure leaves open-position management available.
- Two same-time signals do not share limits incorrectly.
- A price gap past a stop fills at the worse price.
- Prompt-injection text in a news story is treated only as ordinary data.
- A process restart does not duplicate an order or lose reconciliation.
- Broker reconciliation mismatch blocks new entries and alerts.
- The external uptime monitor detects a supervisor heartbeat failure.

## Suggested execution order

1. Phase 1 — data download and validation.
2. Session 1 — foundation.
3. Session 2 — indicators.
4. Session 3 — risk.
5. Session 4 — simulated engine.
6. Session 5 — backtest.
7. Session 6 — live feed and execution.
8. Session 7 — paper run A.
9. Session 8 — news.
10. Session 9 — analyst and debate, then paper run B.
11. Session 10 — API and dashboard.
12. Phase 5 — static IP and small live capital.
13. Phase 6 — isolated live news trading.

The README's standing session order places the dashboard in session 10, after the analyst/debate session. The dashboard can be implemented earlier for operational visibility if it remains read-only and cannot place real orders.
