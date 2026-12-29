from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from trader.brokers.base import Candle, Signal, TradingCosts
from trader.brokers.simulated import SimulatedBroker
from trader.engine import BacktestEngine
from trader.risk import RiskResult


D = Decimal
IST = ZoneInfo("Asia/Kolkata")
START = datetime(2026, 12, 29, 9, 15, tzinfo=IST)
SIGNAL = Signal(
    symbol="RELIANCE",
    strategy="breakout",
    side="long",
    horizon="intraday",
    entry_price=D("100"),
    stop_price=D("95"),
    target_price=D("110"),
)


def candle(offset, open_price, high, low, close):
    return Candle(
        timestamp=START + timedelta(minutes=5 * offset),
        symbol="RELIANCE",
        open=D(str(open_price)),
        high=D(str(high)),
        low=D(str(low)),
        close=D(str(close)),
    )


def make_broker():
    return SimulatedBroker(
        TradingCosts(
            brokerage_per_order=D("0"),
            stt_pct=D("0"),
            exchange_fee_pct=D("0"),
            gst_pct=D("0"),
            stamp_duty_pct=D("0"),
            sebi_fee_pct=D("0"),
            slippage_pct=D("0"),
        )
    )


def approved(quantity=10):
    return RiskResult(
        approved=True,
        quantity=quantity,
        amount_at_risk=D("50") * quantity,
        estimated_cost=D("0"),
        risk_pct=D("0.5"),
        failed_rules=(),
    )


def test_engine_fills_next_candle_then_places_protective_orders():
    broker = make_broker()
    decisions = []
    fills = []
    engine = BacktestEngine(
        broker,
        signal_for=lambda candle: SIGNAL if candle.timestamp == START else None,
        check_signal=lambda _signal: approved(),
        on_decision=lambda signal, result: decisions.append((signal, result)),
        on_fill=fills.append,
    )

    result = engine.run(
        [
            candle(0, 101, 102, 100, 101),
            candle(1, 99, 101, 98, 100),
            candle(2, 100, 111, 94, 102),
        ]
    )

    assert len(decisions) == 1
    assert [fill.purpose for fill in fills] == ["entry", "stop"]
    assert [fill.purpose for fill in result.fills] == ["entry", "stop"]
    assert broker.positions() == []
    assert {order.purpose: order.status for order in broker.orders()} == {
        "entry": "filled",
        "stop": "filled",
        "target": "cancelled",
    }


def test_engine_does_not_place_order_when_risk_check_rejects():
    broker = make_broker()
    rejected = RiskResult(
        approved=False,
        quantity=0,
        amount_at_risk=D("0"),
        estimated_cost=D("0"),
        risk_pct=D("0.5"),
        failed_rules=("daily_loss_limit",),
    )
    engine = BacktestEngine(
        broker,
        signal_for=lambda _candle: SIGNAL,
        check_signal=lambda _signal: rejected,
    )

    result = engine.run([candle(0, 100, 101, 99, 100)])

    assert len(result.decisions) == 1
    assert broker.orders() == []


def test_engine_entry_gate_blocks_signal_generation():
    broker = make_broker()
    calls = []
    engine = BacktestEngine(
        broker,
        signal_for=lambda _candle: calls.append("signal") or SIGNAL,
        check_signal=lambda _signal: approved(),
        entry_allowed=lambda _timestamp: False,
    )

    engine.run([candle(0, 100, 101, 99, 100)])

    assert calls == []
    assert broker.orders() == []


def test_engine_rejects_reprocessing_same_candles_without_duplicate_fills():
    broker = make_broker()
    engine = BacktestEngine(
        broker,
        signal_for=lambda candle: SIGNAL if candle.timestamp == START else None,
        check_signal=lambda _signal: approved(),
    )
    candles = [candle(0, 101, 102, 100, 101), candle(1, 99, 101, 98, 100)]
    engine.run(candles)
    saved_fill_count = len(broker.fills)

    with pytest.raises(ValueError, match="timestamps must increase"):
        engine.run(candles)

    assert len(broker.fills) == saved_fill_count
    assert len(broker.positions()) == 1


def test_engine_rejects_non_riskresult_checker_return():
    engine = BacktestEngine(
        make_broker(),
        signal_for=lambda _candle: SIGNAL,
        check_signal=lambda _signal: {"approved": True},
    )

    with pytest.raises(TypeError, match="RiskResult"):
        engine.run([candle(0, 100, 101, 99, 100)])


def test_engine_cancels_intraday_entry_orders_at_1430():
    broker = make_broker()
    engine = BacktestEngine(
        broker,
        signal_for=lambda item: SIGNAL if item.timestamp == START + timedelta(minutes=310) else None,
        check_signal=lambda _signal: approved(),
    )
    candles = [candle(offset, 101, 102, 100, 101) for offset in range(64)]

    engine.run(candles)

    assert len(broker.orders()) == 1
    assert broker.orders()[0].purpose == "entry"
    assert broker.orders()[0].status == "cancelled"
    assert broker.positions() == []


def test_engine_does_not_submit_intraday_entries_at_or_after_1430():
    broker = make_broker()
    engine = BacktestEngine(
        broker,
        signal_for=lambda item: SIGNAL if item.timestamp >= START + timedelta(minutes=315) else None,
        check_signal=lambda _signal: approved(),
    )

    engine.run([candle(63, 100, 101, 99, 100), candle(69, 100, 101, 99, 100)])

    assert broker.orders() == []


def test_engine_squares_off_intraday_at_1500_open_in_backtest_mode():
    broker = make_broker()
    engine = BacktestEngine(
        broker,
        signal_for=lambda item: SIGNAL if item.timestamp == START + timedelta(minutes=305) else None,
        check_signal=lambda _signal: approved(),
    )
    candles = [
        candle(offset, 100, 101, 99, 100)
        for offset in range(70)
    ]
    candles[-1] = candle(69, 100, 120, 90, 110)

    result = engine.run(candles)

    assert [fill.purpose for fill in result.fills] == ["entry", "exit"]
    assert result.fills[-1].timestamp == START + timedelta(minutes=345)
    assert result.fills[-1].price == D("100")
    assert broker.positions() == []
    assert {item.purpose: item.status for item in broker.orders()} == {
        "entry": "filled",
        "stop": "cancelled",
        "target": "cancelled",
        "exit": "filled",
    }
