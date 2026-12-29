from datetime import datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest

from trader.brokers.base import Candle, Signal
from trader.brokers.simulated import SimulatedBroker
from trader.costs import load_cost_schedules
from trader.engine import BacktestEngine
from trader.portfolio import Portfolio, RiskGate


IST = ZoneInfo("Asia/Kolkata")
OPEN = datetime(2026, 12, 28, 9, 15, tzinfo=IST)
COSTS = load_cost_schedules().with_slippage(D("0"))
SETTINGS = {
    "daily_loss_limit_pct": D("2"), "max_open_positions": D("3"), "max_position_pct": D("33"),
    "max_positions_per_sector": D("1"), "min_target_stop_ratio": D("2"),
    "min_profit_cost_ratio": D("4"), "risk_pct.breakout": D("0.5"),
}
SECTORS = {"AAA": "Banks", "BBB": "Banks", "CCC": "Energy", "DDD": "Autos", "EEE": "Metals"}


def signal(symbol, **changes):
    values = dict(symbol=symbol, strategy="breakout", side="long", horizon="intraday",
                  entry_price=D("250"), stop_price=D("246"), target_price=D("258"))
    values.update(changes)
    return Signal(**values)


def bar(step, symbol, o=251, h=252, l=250.5, c=251, day=0):
    return Candle(OPEN + timedelta(days=day, minutes=5 * step), symbol, *(D(str(x)) for x in (o, h, l, c)))


def build(signals):
    portfolio = Portfolio(D("200000"))
    engine = BacktestEngine(
        SimulatedBroker(COSTS),
        signal_for=lambda candle: signals.get((candle.timestamp, candle.symbol)),
        check_signal=RiskGate(portfolio, SETTINGS, SECTORS, COSTS),
        portfolio=portfolio,
    )
    return portfolio, engine


def test_unfilled_entries_count_before_they_fill():
    portfolio, engine = build({(OPEN, s): signal(s) for s in SECTORS})
    result = engine.run([bar(0, s) for s in SECTORS] + [bar(1, s) for s in SECTORS])
    rules = {s.symbol: r.failed_rules for s, r in result.decisions}
    assert rules["AAA"] == ()
    assert rules["BBB"] == ("max_positions_per_sector",)
    assert rules["CCC"] == rules["DDD"] == ()
    assert "max_open_positions" in rules["EEE"]


def test_cancelled_entries_free_their_risk():
    portfolio, engine = build({(OPEN, "AAA"): signal("AAA")})
    engine.run([bar(0, "AAA"), bar(1, "AAA")])
    assert portfolio.entry_orders == {}
    assert portfolio.account_state(SECTORS).pending_entries == ()


def test_half_size_signal_halves_the_quantity():
    portfolio, engine = build({(OPEN, "AAA"): signal("AAA", size_factor=D("0.5"))})
    result = engine.run([bar(0, "AAA")])
    assert result.decisions[0][1].quantity == 125


def test_a_loss_reduces_what_may_be_risked_later_that_day():
    portfolio, engine = build({(OPEN, "AAA"): signal("AAA")})
    engine.run([bar(0, "AAA"), bar(1, "AAA", 250, 250.5, 245, 246), bar(2, "AAA", 246, 247, 245, 246)])
    book = portfolio.closed[0]
    assert book.exit_reason == "stop"
    assert portfolio.daily_loss == 1000 + book.costs
    portfolio.start_day(OPEN.date() + timedelta(days=1))
    assert portfolio.daily_loss == 0
    assert portfolio.day_capital == D("200000") - 1000 - book.costs


def test_a_stop_moved_past_entry_carries_no_open_risk():
    portfolio, engine = build({(OPEN, "AAA"): signal("AAA", horizon="swing")})
    engine.run([bar(0, "AAA"), bar(1, "AAA", 250, 251, 249, 250)])
    book = next(iter(portfolio.open.values()))
    assert book.open_risk == 1000
    book.stop = D("251")
    assert book.open_risk == 0


def test_unfilled_swing_entry_expires_at_the_end_of_the_day():
    portfolio, engine = build({(OPEN, "AAA"): signal("AAA", horizon="swing")})
    engine.run([bar(0, "AAA"), bar(0, "AAA", 249, 250, 248, 249, day=1)])
    assert engine.broker.orders()[0].status == "cancelled"
    assert portfolio.open == {}


def test_unknown_sector_stops_the_run():
    portfolio, engine = build({(OPEN, "ZZZ"): signal("ZZZ")})
    with pytest.raises(ValueError, match="sector"):
        engine.run([bar(0, "ZZZ")])
