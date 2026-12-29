"""Persistence against a real PostgreSQL server.

    docker compose up -d db
    TEST_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/postgres pytest tests/test_store.py

The user needs CREATEDB. A temporary database is created and dropped.
"""
from datetime import timedelta
from decimal import Decimal as D
import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from tests.test_portfolio import COSTS, OPEN, SECTORS, bar, signal
from trader.backtest import run_backtest
from trader.portfolio import Portfolio, RiskGate
from trader.store import RunStore, load_settings, sync_instruments


URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")


@pytest.fixture(scope="module")
def db():
    from alembic import command
    from alembic.config import Config

    name = "test_" + uuid.uuid4().hex[:12]
    admin = create_engine(URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text("CREATE DATABASE " + name))
    url = make_url(URL).set(database=name).render_as_string(hide_password=False)
    before = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    engine = create_engine(url)
    try:
        command.upgrade(Config("alembic.ini"), "head")
        command.downgrade(Config("alembic.ini"), "base")
        command.upgrade(Config("alembic.ini"), "head")
        yield engine
    finally:
        engine.dispose()
        if before is None:
            del os.environ["DATABASE_URL"]
        else:
            os.environ["DATABASE_URL"] = before
        with admin.connect() as connection:
            connection.execute(text("DROP DATABASE " + name))
        admin.dispose()


def rows(db, sql, **values):
    with db.connect() as connection:
        return [tuple(row) for row in connection.execute(text(sql), values)]


SIGNALS = {
    (OPEN, "AAA"): signal("AAA", nifty_regime="rising", stock_regime="rising"),
    (OPEN, "BBB"): signal("BBB"),                         # same sector: rejected
    (OPEN, "CCC"): signal("CCC", horizon="swing"),        # held overnight
    (OPEN, "DDD"): signal("DDD"),                         # never fills
}
DIP = (250, 251, 249, 250)
CANDLES = (
    [bar(0, s) for s in ("AAA", "BBB", "CCC", "DDD")]
    + [bar(1, "AAA", *DIP), bar(1, "BBB"), bar(1, "CCC", *DIP), bar(1, "DDD")]
    + [bar(2, "AAA", 257, 259, 256, 258), bar(2, "CCC", 251, 252, 250, 251)]
    + [bar(0, "CCC", 245, 246, 244, 245, day=1)]          # gaps through its stop
)


def backtest(db, candles=CANDLES):
    return run_backtest(db, candles, lambda c: SIGNALS.get((c.timestamp, c.symbol)),
                        SECTORS, COSTS, D("200000"), "test")


def test_a_full_run_is_saved_and_reconciles(db):
    run_id, portfolio = backtest(db)

    checks = rows(db, """SELECT i.symbol, c.approved, c.failed_rules FROM risk_checks c
        JOIN signals USING (signal_id) JOIN instruments i USING (instrument_id)
        WHERE run_id = :r ORDER BY 1""", r=run_id)
    assert checks == [("AAA", True, []), ("BBB", False, ["max_positions_per_sector"]),
                      ("CCC", True, []), ("DDD", True, [])]

    orders = rows(db, """SELECT i.symbol, o.purpose, o.status, o.position_id IS NOT NULL FROM orders o
        JOIN signals s USING (signal_id) JOIN instruments i USING (instrument_id)
        WHERE o.run_id = :r ORDER BY 1, 2""", r=run_id)
    assert orders == [
        ("AAA", "entry", "filled", True), ("AAA", "stop", "cancelled", True), ("AAA", "target", "filled", True),
        ("CCC", "entry", "filled", True), ("CCC", "stop", "filled", True), ("CCC", "target", "cancelled", True),
        ("DDD", "entry", "cancelled", False),
    ]

    journal = rows(db, """SELECT i.symbol, j.gross_pnl, j.costs, j.net_pnl, j.exit_reason, j.nifty_regime
        FROM trade_journal j JOIN positions USING (position_id) JOIN instruments i USING (instrument_id)
        WHERE run_id = :r ORDER BY 1""", r=run_id)
    by_hand_ccc = COSTS.delivery.charges(250, D("250"), "buy") + COSTS.delivery.charges(250, D("245"), "sell") + D("15.34")
    assert journal[0] == ("AAA", D("2000.00"), D("67.71"), D("1932.29"), "target", "rising")
    assert journal[1][1:5] == (D("-1250.00"), by_hand_ccc, D("-1250.00") - by_hand_ccc, "stop")

    days = rows(db, """SELECT realised, costs, unrealised, closing_capital FROM daily_pnl
        WHERE run_id = :r ORDER BY day""", r=run_id)
    assert days[0][2] == D("250.00")                       # CCC closed at 251
    net = sum(day[0] - day[1] for day in days)
    assert net == sum(row[3] for row in journal)
    assert days[-1][3] == D("200000") + net == portfolio.day_result().closing_capital

    fees = rows(db, """SELECT sum(charges + charge_adjustment) FROM fills JOIN orders USING (order_id)
        WHERE run_id = :r""", r=run_id)
    assert fees[0][0] == sum(row[2] for row in journal)
    assert rows(db, "SELECT ended_at IS NOT NULL FROM runs WHERE run_id = :r", r=run_id) == [(True,)]


def test_repeating_a_backtest_gives_the_same_result_in_its_own_run(db):
    first, _ = backtest(db)
    second, _ = backtest(db)
    sql = """SELECT i.symbol, f.quantity, f.price, f.charges, f.filled_at FROM fills f
        JOIN orders o USING (order_id) JOIN signals USING (signal_id)
        JOIN instruments i USING (instrument_id) WHERE o.run_id = :r ORDER BY f.fill_id"""
    assert first != second
    assert rows(db, sql, r=first) == rows(db, sql, r=second) != []


def test_a_crash_keeps_finished_days_and_discards_the_broken_one(db):
    def broken():
        yield from CANDLES[:-1]
        yield bar(0, "CCC", day=1)
        yield bar(0, "CCC", day=1)                          # repeated candle: engine refuses

    with pytest.raises(ValueError, match="timestamps must increase"):
        backtest(db, broken())
    run_id = rows(db, "SELECT max(run_id) FROM runs")[0][0]
    assert len(rows(db, "SELECT 1 FROM daily_pnl WHERE run_id = :r", r=run_id)) == 1
    assert rows(db, "SELECT level FROM system_events WHERE run_id = :r", r=run_id) == [("error",)]


def test_database_refuses_an_entry_whose_risk_check_failed(db):
    with db.connect() as connection:
        sync_instruments(connection, SECTORS)
        store = RunStore(connection, "paper", D("200000"), "test")
        portfolio = Portfolio(D("200000"))
        portfolio.start_day(OPEN.date())
        gate = RiskGate(portfolio, load_settings(connection), SECTORS, COSTS)
        bad = signal("AAA", target_price=D("251"))
        result = gate(bad)
        assert not result.approved
        store.decision(bad, result, OPEN)
        from trader.brokers.base import Order
        with pytest.raises(IntegrityError):
            store.order_created(Order("9E1", "AAA", "entry", "buy", "limit", 10, D("250")), OPEN)
        connection.rollback()


def test_paper_order_is_committed_before_the_broker_gets_it(db):
    from trader.brokers.base import Order
    with db.connect() as connection:
        sync_instruments(connection, SECTORS)
        store = RunStore(connection, "paper", D("200000"), "test")
        portfolio = Portfolio(D("200000"))
        portfolio.start_day(OPEN.date())
        good = signal("AAA")
        store.decision(good, RiskGate(portfolio, load_settings(connection), SECTORS, COSTS)(good), OPEN)
        client_id = store.order_id_prefix + "E000000001"
        store.order_created(Order(client_id, "AAA", "entry", "buy", "limit", 250, D("250")), OPEN)
        assert rows(db, "SELECT status FROM orders WHERE client_order_id = :c", c=client_id) == [("created",)]
