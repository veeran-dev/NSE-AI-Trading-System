"""Create initial trading schema.

Revision ID: 0001
Revises:
Create Date: 2026-12-28
"""

from alembic import op


revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


UPGRADE_SQL = r"""
CREATE TABLE sectors (
    sector_id SMALLINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE instruments (
    instrument_id INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    symbol TEXT NOT NULL UNIQUE,
    kite_token BIGINT UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('stock', 'index')),
    sector_id SMALLINT REFERENCES sectors,
    tick_size NUMERIC(8,4) NOT NULL DEFAULT 0.05,
    delisted_on DATE
);

CREATE TABLE universe_periods (
    instrument_id INT NOT NULL REFERENCES instruments,
    valid_from DATE NOT NULL,
    valid_to DATE CHECK (valid_to >= valid_from),
    PRIMARY KEY (instrument_id, valid_from)
);

CREATE TABLE trading_days (
    day DATE PRIMARY KEY,
    opens_at TIME NOT NULL DEFAULT '09:15',
    closes_at TIME NOT NULL DEFAULT '15:30'
);

CREATE TABLE corporate_events (
    event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    instrument_id INT NOT NULL REFERENCES instruments,
    event_date DATE NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('results', 'dividend', 'split', 'bonus', 'other')),
    details TEXT,
    UNIQUE (instrument_id, event_date, kind)
);

CREATE TABLE runs (
    run_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    mode TEXT NOT NULL CHECK (mode IN ('backtest', 'paper', 'live')),
    code_version TEXT NOT NULL,
    starting_capital NUMERIC(14,2) NOT NULL CHECK (starting_capital > 0),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    notes TEXT
);
CREATE UNIQUE INDEX one_active_live_run ON runs (mode)
    WHERE mode = 'live' AND ended_at IS NULL;

CREATE TABLE strategies (
    strategy_id SMALLINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE settings (
    name TEXT PRIMARY KEY,
    value NUMERIC NOT NULL,
    min_value NUMERIC NOT NULL,
    max_value NUMERIC NOT NULL,
    CHECK (value BETWEEN min_value AND max_value)
);

CREATE TABLE setting_changes (
    change_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL REFERENCES settings,
    old_value NUMERIC NOT NULL,
    new_value NUMERIC NOT NULL,
    reason TEXT NOT NULL,
    proposed_by TEXT NOT NULL,
    proposed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    test_run_id BIGINT REFERENCES runs,
    approved_by TEXT,
    applied_at TIMESTAMPTZ,
    CHECK (applied_at IS NULL OR approved_by IS NOT NULL
        OR (name LIKE 'risk!_pct.%' ESCAPE '!' AND new_value < old_value))
);

CREATE TABLE news_items (
    news_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source TEXT NOT NULL,
    url TEXT,
    headline TEXT NOT NULL,
    summary TEXT,
    published_at TIMESTAMPTZ,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    content_hash TEXT NOT NULL UNIQUE,
    duplicate_of BIGINT REFERENCES news_items
);
CREATE INDEX news_items_received_at_idx ON news_items (received_at);

CREATE TABLE news_scores (
    news_id BIGINT NOT NULL REFERENCES news_items,
    instrument_id INT NOT NULL REFERENCES instruments,
    category TEXT NOT NULL,
    direction SMALLINT NOT NULL CHECK (direction IN (-1, 0, 1)),
    impact SMALLINT NOT NULL CHECK (impact BETWEEN 0 AND 100),
    already_known BOOLEAN NOT NULL,
    reason TEXT NOT NULL,
    model TEXT NOT NULL,
    scored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (news_id, instrument_id, model)
);
CREATE INDEX news_scores_instrument_scored_idx ON news_scores (instrument_id, scored_at);

CREATE TABLE regimes (
    run_id BIGINT NOT NULL REFERENCES runs,
    day DATE NOT NULL,
    instrument_id INT NOT NULL REFERENCES instruments,
    regime TEXT NOT NULL CHECK (regime IN ('rising', 'falling', 'sideways', 'volatile')),
    atr_pct NUMERIC(6,3),
    PRIMARY KEY (run_id, day, instrument_id)
);

CREATE TABLE candidates (
    candidate_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES runs,
    day DATE NOT NULL,
    instrument_id INT NOT NULL REFERENCES instruments,
    technical_score NUMERIC(5,2),
    regime_score NUMERIC(5,2),
    news_score NUMERIC(5,2),
    total_score NUMERIC(5,2),
    analyst_ok BOOLEAN,
    analyst_confidence NUMERIC(4,3) CHECK (analyst_confidence BETWEEN 0 AND 1),
    analyst_reason TEXT,
    final_rank SMALLINT CHECK (final_rank BETWEEN 1 AND 10),
    rejected_at TEXT CHECK (rejected_at IN ('universe', 'movement', 'scoring', 'analyst', 'ranking')),
    reject_reason TEXT,
    UNIQUE (run_id, day, instrument_id),
    UNIQUE (run_id, day, final_rank),
    CHECK (final_rank IS NULL OR rejected_at IS NULL)
);

CREATE TABLE signals (
    signal_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES runs,
    candidate_id BIGINT REFERENCES candidates,
    instrument_id INT NOT NULL REFERENCES instruments,
    strategy_id SMALLINT NOT NULL REFERENCES strategies,
    horizon TEXT NOT NULL CHECK (horizon IN ('intraday', 'swing', 'long_term')),
    side TEXT NOT NULL CHECK (side IN ('long', 'short')),
    entry_price NUMERIC(12,2) NOT NULL CHECK (entry_price > 0),
    stop_price NUMERIC(12,2) NOT NULL CHECK (stop_price > 0),
    target_price NUMERIC(12,2) NOT NULL CHECK (target_price > 0),
    win_probability NUMERIC(4,3) CHECK (win_probability BETWEEN 0 AND 1),
    expected_value NUMERIC(12,2),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((side = 'long' AND stop_price < entry_price AND entry_price < target_price)
        OR (side = 'short' AND target_price < entry_price AND entry_price < stop_price))
);
CREATE INDEX signals_run_created_idx ON signals (run_id, created_at);

CREATE TABLE validations (
    signal_id BIGINT PRIMARY KEY REFERENCES signals,
    bull_case TEXT,
    bear_case TEXT,
    debate_passed BOOLEAN,
    past_trades INT,
    past_win_rate NUMERIC(4,3),
    passed BOOLEAN NOT NULL,
    model TEXT
);

CREATE TABLE risk_checks (
    risk_check_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    signal_id BIGINT NOT NULL REFERENCES signals,
    risk_pct NUMERIC(5,3) NOT NULL CHECK (risk_pct > 0),
    quantity INT NOT NULL CHECK (quantity >= 0),
    amount_at_risk NUMERIC(12,2) NOT NULL,
    est_cost NUMERIC(12,2) NOT NULL,
    approved BOOLEAN NOT NULL,
    failed_rules TEXT[] NOT NULL DEFAULT '{}',
    checked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (risk_check_id, signal_id, approved),
    CHECK (NOT approved OR (quantity > 0 AND cardinality(failed_rules) = 0))
);

CREATE TABLE positions (
    position_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES runs,
    signal_id BIGINT NOT NULL UNIQUE REFERENCES signals,
    instrument_id INT NOT NULL REFERENCES instruments,
    side TEXT NOT NULL CHECK (side IN ('long', 'short')),
    open_quantity INT NOT NULL CHECK (open_quantity >= 0),
    avg_entry NUMERIC(12,4) NOT NULL,
    current_stop NUMERIC(12,2) NOT NULL,
    opened_at TIMESTAMPTZ NOT NULL,
    closed_at TIMESTAMPTZ,
    CHECK ((closed_at IS NULL) = (open_quantity > 0))
);
CREATE UNIQUE INDEX one_open_position ON positions (run_id, instrument_id)
    WHERE closed_at IS NULL;

CREATE TABLE orders (
    order_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    client_order_id TEXT NOT NULL UNIQUE CHECK (client_order_id ~ '^[A-Za-z0-9]{1,20}$'),
    broker_order_id TEXT UNIQUE,
    run_id BIGINT NOT NULL REFERENCES runs,
    signal_id BIGINT NOT NULL REFERENCES signals,
    position_id BIGINT REFERENCES positions,
    purpose TEXT NOT NULL CHECK (purpose IN ('entry', 'stop', 'target', 'exit')),
    side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    order_type TEXT NOT NULL CHECK (order_type IN ('limit', 'stop_limit')),
    quantity INT NOT NULL CHECK (quantity > 0),
    limit_price NUMERIC(12,2) NOT NULL,
    trigger_price NUMERIC(12,2),
    status TEXT NOT NULL DEFAULT 'created' CHECK (status IN
        ('created', 'sent', 'open', 'partial', 'filled', 'cancelled', 'rejected', 'unknown')),
    status_message TEXT,
    risk_check_id BIGINT,
    risk_approved BOOLEAN NOT NULL DEFAULT TRUE CHECK (risk_approved),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (risk_check_id, signal_id, risk_approved)
        REFERENCES risk_checks (risk_check_id, signal_id, approved),
    CHECK (purpose <> 'entry' OR risk_check_id IS NOT NULL),
    CHECK (order_type <> 'stop_limit' OR trigger_price IS NOT NULL)
);
CREATE UNIQUE INDEX one_live_entry ON orders (signal_id)
    WHERE purpose = 'entry' AND status NOT IN ('cancelled', 'rejected');
CREATE INDEX orders_run_status_idx ON orders (run_id, status);

CREATE TABLE fills (
    fill_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id BIGINT NOT NULL REFERENCES orders,
    broker_trade_id TEXT NOT NULL,
    quantity INT NOT NULL CHECK (quantity > 0),
    price NUMERIC(12,2) NOT NULL,
    filled_at TIMESTAMPTZ NOT NULL,
    UNIQUE (order_id, broker_trade_id)
);

CREATE TABLE daily_pnl (
    run_id BIGINT NOT NULL REFERENCES runs,
    day DATE NOT NULL,
    realised NUMERIC(14,2) NOT NULL DEFAULT 0,
    unrealised NUMERIC(14,2) NOT NULL DEFAULT 0,
    costs NUMERIC(14,2) NOT NULL DEFAULT 0,
    closing_capital NUMERIC(14,2),
    trading_stopped BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (run_id, day)
);

CREATE TABLE trade_journal (
    position_id BIGINT PRIMARY KEY REFERENCES positions,
    strategy_id SMALLINT NOT NULL REFERENCES strategies,
    nifty_regime TEXT NOT NULL,
    stock_regime TEXT NOT NULL,
    gross_pnl NUMERIC(14,2) NOT NULL,
    costs NUMERIC(14,2) NOT NULL,
    net_pnl NUMERIC(14,2) GENERATED ALWAYS AS (gross_pnl - costs) STORED,
    planned_risk NUMERIC(12,2) NOT NULL CHECK (planned_risk > 0),
    exit_reason TEXT NOT NULL CHECK (exit_reason IN
        ('stop', 'target', 'trailing_stop', 'square_off', 'news', 'kill_switch', 'manual')),
    review_notes TEXT
);

CREATE VIEW strategy_scores AS
SELECT r.mode, p.run_id, s.name AS strategy, j.nifty_regime, j.stock_regime,
       count(*) AS trades,
       round(avg((j.net_pnl > 0)::int), 3) AS win_rate,
       round(avg(j.net_pnl) FILTER (WHERE j.net_pnl > 0), 2) AS avg_win,
       round(avg(j.net_pnl) FILTER (WHERE j.net_pnl <= 0), 2) AS avg_loss,
       round(avg(j.net_pnl / j.planned_risk), 3) AS avg_r,
       sum(j.net_pnl) AS net_pnl
FROM trade_journal j
JOIN positions p USING (position_id)
JOIN runs r USING (run_id)
JOIN strategies s ON s.strategy_id = j.strategy_id
GROUP BY r.mode, p.run_id, s.name, j.nifty_regime, j.stock_regime;

CREATE TABLE system_events (
    event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    run_id BIGINT REFERENCES runs,
    component TEXT NOT NULL,
    level TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error', 'critical')),
    message TEXT NOT NULL,
    details JSONB
);
CREATE INDEX system_events_at_idx ON system_events (at);

CREATE TABLE ai_calls (
    call_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    run_id BIGINT REFERENCES runs,
    agent TEXT NOT NULL CHECK (agent IN ('news', 'analyst', 'bull', 'bear', 'judge', 'review')),
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    input JSONB NOT NULL,
    answer JSONB,
    error TEXT,
    seconds NUMERIC(8,2),
    cost_inr NUMERIC(10,4)
);
CREATE INDEX ai_calls_at_idx ON ai_calls (at);

CREATE TABLE kill_switch (
    only_row BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (only_row),
    is_on BOOLEAN NOT NULL DEFAULT TRUE,
    reason TEXT NOT NULL DEFAULT 'initial state',
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO kill_switch DEFAULT VALUES;

INSERT INTO settings (name, value, min_value, max_value) VALUES
    ('daily_loss_limit_pct', 2, 1, 3),
    ('max_open_positions', 3, 1, 5),
    ('max_position_pct', 33, 10, 33),
    ('max_positions_per_sector', 1, 1, 2),
    ('min_target_stop_ratio', 2, 1.5, 5),
    ('min_profit_cost_ratio', 4, 3, 10);

INSERT INTO strategies (name) VALUES
    ('breakout'), ('trend_following'), ('mean_reversion'), ('relative_strength'), ('news_momentum');

INSERT INTO settings (name, value, min_value, max_value)
SELECT 'risk_pct.' || name, 0.5, 0.5, 1 FROM strategies;
"""

DOWNGRADE_SQL = r"""
DROP TABLE IF EXISTS ai_calls CASCADE;
DROP TABLE IF EXISTS system_events CASCADE;
DROP VIEW IF EXISTS strategy_scores CASCADE;
DROP TABLE IF EXISTS trade_journal CASCADE;
DROP TABLE IF EXISTS daily_pnl CASCADE;
DROP TABLE IF EXISTS fills CASCADE;
DROP TABLE IF EXISTS orders CASCADE;
DROP TABLE IF EXISTS positions CASCADE;
DROP TABLE IF EXISTS risk_checks CASCADE;
DROP TABLE IF EXISTS validations CASCADE;
DROP TABLE IF EXISTS signals CASCADE;
DROP TABLE IF EXISTS candidates CASCADE;
DROP TABLE IF EXISTS regimes CASCADE;
DROP TABLE IF EXISTS news_scores CASCADE;
DROP TABLE IF EXISTS news_items CASCADE;
DROP TABLE IF EXISTS setting_changes CASCADE;
DROP TABLE IF EXISTS settings CASCADE;
DROP TABLE IF EXISTS strategies CASCADE;
DROP TABLE IF EXISTS runs CASCADE;
DROP TABLE IF EXISTS corporate_events CASCADE;
DROP TABLE IF EXISTS trading_days CASCADE;
DROP TABLE IF EXISTS universe_periods CASCADE;
DROP TABLE IF EXISTS instruments CASCADE;
DROP TABLE IF EXISTS sectors CASCADE;
DROP TABLE IF EXISTS kill_switch CASCADE;
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
