from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from trader.brokers.base import Candle, Order, TradingCosts
from trader.brokers.simulated import SimulatedBroker


D = Decimal
IST = ZoneInfo("Asia/Kolkata")
START = datetime(2026, 12, 29, 9, 15, tzinfo=IST)


def costs(**overrides):
    values = {
        "brokerage_per_order": D("20"),
        "stt_pct": D("0.025"),
        "exchange_fee_pct": D("0.01"),
        "gst_pct": D("18"),
        "stamp_duty_pct": D("0.003"),
        "sebi_fee_pct": D("0.0001"),
        "slippage_pct": D("0.1"),
    }
    values.update(overrides)
    return TradingCosts(**values)


def candle(offset, open_price, high, low, close):
    return Candle(
        timestamp=START + timedelta(minutes=5 * offset),
        symbol="RELIANCE",
        open=D(str(open_price)),
        high=D(str(high)),
        low=D(str(low)),
        close=D(str(close)),
    )


def order(client_id, purpose, side, order_type, qty, limit, trigger=None, position_id=None):
    return Order(
        client_order_id=client_id,
        symbol="RELIANCE",
        purpose=purpose,
        side=side,
        order_type=order_type,
        quantity=qty,
        limit_price=D(str(limit)),
        trigger_price=None if trigger is None else D(str(trigger)),
        position_id=position_id,
    )


def broker():
    return SimulatedBroker(costs())


def test_limit_entry_fills_only_after_the_signal_candle_and_only_through_limit():
    sim = broker()
    sim.process_candle(candle(0, 100, 101, 99, 100))
    sim.place(order("ENTRY1", "entry", "buy", "limit", 10, 100))

    assert sim.process_candle(candle(1, 101, 102, 100, 101)) == []
    fills = sim.process_candle(candle(2, 100, 101, 99, 100))

    assert len(fills) == 1
    assert fills[0].price == D("100.100")
    assert sim.positions()[0].quantity == 10


def test_limit_order_does_not_fill_on_a_touch_without_trading_through():
    sim = broker()
    sim.place(order("ENTRY1", "entry", "buy", "limit", 10, 100))

    assert sim.process_candle(candle(0, 101, 102, 100, 101)) == []
    assert sim.orders()[0].status == "open"


def test_market_gap_past_stop_fills_at_open_not_stop():
    sim = broker()
    sim.place(order("ENTRY1", "entry", "buy", "limit", 10, 100))
    sim.process_candle(candle(0, 99, 101, 98, 100))
    position = sim.positions()[0]
    sim.place(
        order(
            "STOP1",
            "stop",
            "sell",
            "stop_limit",
            10,
            95,
            trigger=95,
            position_id=position.position_id,
        )
    )

    fills = sim.process_candle(candle(1, 90, 93, 89, 91))

    assert len(fills) == 1
    assert fills[0].price == D("89.910")
    assert fills[0].purpose == "stop"
    assert sim.positions() == []


def test_short_position_stop_uses_mirrored_gap_rule():
    sim = broker()
    sim.place(order("SHORT1", "entry", "sell", "limit", 10, 100))
    sim.process_candle(candle(0, 101, 102, 99, 100))
    position = sim.positions()[0]
    assert position.side == "short"
    sim.place(
        order(
            "COVER1",
            "stop",
            "buy",
            "stop_limit",
            10,
            105,
            trigger=105,
            position_id=position.position_id,
        )
    )

    fills = sim.process_candle(candle(1, 110, 112, 108, 109))

    assert len(fills) == 1
    assert fills[0].purpose == "stop"
    assert fills[0].price == D("110.110")
    assert sim.positions() == []


def test_stop_is_assumed_before_target_when_both_are_touched():
    sim = broker()
    sim.place(order("ENTRY1", "entry", "buy", "limit", 10, 100))
    sim.process_candle(candle(0, 99, 101, 98, 100))
    position = sim.positions()[0]
    sim.place(
        order(
            "TARGET1",
            "target",
            "sell",
            "limit",
            10,
            105,
            position_id=position.position_id,
        )
    )
    sim.place(
        order(
            "STOP1",
            "stop",
            "sell",
            "stop_limit",
            10,
            95,
            trigger=95,
            position_id=position.position_id,
        )
    )

    fills = sim.process_candle(candle(1, 100, 106, 94, 102))

    assert [fill.purpose for fill in fills] == ["stop"]
    assert {item.client_order_id: item.status for item in sim.orders()} == {
        "ENTRY1": "filled",
        "STOP1": "filled",
        "TARGET1": "cancelled",
    }


def test_stop_trigger_without_limit_fill_suppresses_target_that_bar():
    sim = broker()
    sim.place(order("ENTRY1", "entry", "buy", "limit", 10, 100))
    sim.process_candle(candle(0, 99, 101, 98, 100))
    position = sim.positions()[0]
    sim.place(
        order(
            "TARGET1",
            "target",
            "sell",
            "limit",
            10,
            105,
            position_id=position.position_id,
        )
    )
    sim.place(
        order(
            "STOP1",
            "stop",
            "sell",
            "stop_limit",
            10,
            94,
            trigger=95,
            position_id=position.position_id,
        )
    )

    assert sim.process_candle(candle(1, 100, 106, 95, 102)) == []
    assert sim.orders()[1].status == "open"
    assert sim.orders()[2].status == "open"


def test_partial_exit_reduces_remaining_sibling_stop_quantity():
    sim = broker()
    sim.place(order("ENTRY1", "entry", "buy", "limit", 10, 100))
    sim.process_candle(candle(0, 99, 101, 98, 100))
    position = sim.positions()[0]
    sim.place(
        order(
            "TARGET1",
            "target",
            "sell",
            "limit",
            5,
            105,
            position_id=position.position_id,
        )
    )
    sim.place(
        order(
            "STOP1",
            "stop",
            "sell",
            "stop_limit",
            10,
            95,
            trigger=95,
            position_id=position.position_id,
        )
    )

    sim.process_candle(candle(1, 104, 106, 103, 105))

    assert sim.positions()[0].quantity == 5
    assert next(item for item in sim.orders() if item.client_order_id == "STOP1").quantity == 5


def test_rejects_duplicate_client_order_ids_and_entry_for_open_symbol():
    sim = broker()
    first = order("ENTRY1", "entry", "buy", "limit", 10, 100)
    sim.place(first)
    with pytest.raises(ValueError, match="client_order_id"):
        sim.place(first)
    with pytest.raises(ValueError, match="entry"):
        sim.place(order("ENTRY2", "entry", "buy", "limit", 10, 99))


def test_costs_charge_both_sides_and_apply_adverse_slippage():
    model = costs()

    buy_price = model.adjust_price(D("100"), "buy")
    buy_cost = model.charges(10, buy_price, "buy")
    sell_price = model.adjust_price(D("100"), "sell")
    sell_cost = model.charges(10, sell_price, "sell")

    assert buy_price == D("100.100")
    assert buy_cost == D("23.75")
    assert sell_price == D("99.900")
    assert sell_cost > D("20")
    assert model.round_trip_cost(10, D("99"), D("106"), "long") == D("47.74")


def test_hand_calculated_round_trip_includes_slippage_and_each_order_cost():
    sim = broker()
    sim.place(order("ENTRY1", "entry", "buy", "limit", 10, 100))
    entry_fill = sim.process_candle(candle(0, 99, 101, 98, 100))[0]
    position = sim.positions()[0]
    sim.place(
        order(
            "TARGET1",
            "target",
            "sell",
            "limit",
            10,
            105,
            position_id=position.position_id,
        )
    )
    exit_fill = sim.process_candle(candle(1, 106, 107, 105, 106))[0]

    gross_pnl = (exit_fill.price - entry_fill.price) * 10
    net_pnl = gross_pnl - entry_fill.charges - exit_fill.charges

    assert entry_fill.price == D("99.099")
    assert exit_fill.price == D("105.894")
    assert entry_fill.charges == D("23.75")
    assert exit_fill.charges == D("23.99")
    assert net_pnl == D("20.21")
    assert sim.positions() == []


def test_modified_stop_price_is_used_for_subsequent_candles():
    sim = broker()
    sim.place(order("ENTRY1", "entry", "buy", "limit", 10, 100))
    sim.process_candle(candle(0, 99, 101, 98, 100))
    position = sim.positions()[0]
    broker_id = sim.place(
        order(
            "STOP1",
            "stop",
            "sell",
            "stop_limit",
            10,
            95,
            trigger=95,
            position_id=position.position_id,
        )
    )
    sim.modify(broker_id, D("98"), D("98"))

    fills = sim.process_candle(candle(1, 100, 101, 97, 99))

    assert len(fills) == 1
    assert fills[0].purpose == "stop"
