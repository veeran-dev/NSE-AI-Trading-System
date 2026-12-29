from datetime import datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest

from trader.brokers.base import Candle, Order, Signal
from trader.brokers.simulated import SimulatedBroker
from trader.costs import load_cost_schedules


IST = ZoneInfo("Asia/Kolkata")
MONDAY = datetime(2026, 12, 28, 10, 0, tzinfo=IST)
SCHEDULES = load_cost_schedules()
NO_SLIPPAGE = SCHEDULES.with_slippage(D("0"))


def flat(when, price, symbol="INFY"):
    price = D(str(price))
    return Candle(when, symbol, price, price, price, price)


def hold(broker, product, exits, symbol="INFY", opened=MONDAY, tag="A"):
    """Buy 250 at 250, then exit as [(when, price, quantity)]. Returns all fills."""
    broker.place(Order(tag + "E", symbol, "entry", "buy", "limit", 250, D("251"), product=product))
    fills = broker.process_candle(flat(opened, 250, symbol))
    position_id = fills[0].position_id
    for number, (when, price, quantity) in enumerate(exits):
        broker.place(Order(tag + "T{}".format(number), symbol, "target", "sell", "limit", quantity,
                           D(str(price)) - 1, position_id=position_id, product=product))
        fills += broker.process_candle(flat(when, price, symbol))
    return fills


def total(fills):
    return sum(fill.charges + fill.charge_adjustment for fill in fills)


def test_configuration_records_when_the_rates_were_checked():
    assert SCHEDULES.checked_on.isoformat() == "2026-12-29"
    assert SCHEDULES.intraday.slippage_pct == D("0.05")


@pytest.mark.parametrize("product,buy,sell", [
    ("intraday", "26.34", "41.37"),
    ("delivery", "74.21", "66.91"),       # plus the 15.34 DP charge = 82.25
])
def test_hand_calculated_charges(product, buy, sell):
    schedule = NO_SLIPPAGE.for_product(product)
    assert schedule.charges(250, D("250"), "buy") == D(buy)
    assert schedule.charges(250, D("258"), "sell") == D(sell)


def test_brokerage_is_capped_at_twenty_rupees():
    big = NO_SLIPPAGE.intraday.charges(1000, D("250"), "buy")
    assert big == D("40.45")               # 20 + 7.675 + 0.25 + 7.50 + GST 5.0265


def test_same_day_delivery_order_is_charged_as_intraday():
    fills = hold(SimulatedBroker(NO_SLIPPAGE), "delivery", [(MONDAY + timedelta(hours=1), 258, 250)])
    assert fills[0].charges == D("74.21")
    assert fills[1].charge_adjustment == D("-47.87")
    assert total(fills) == D("67.71")


def test_overnight_position_pays_delivery_and_dp_charge():
    fills = hold(SimulatedBroker(NO_SLIPPAGE), "delivery", [(MONDAY + timedelta(days=1), 258, 250)])
    assert fills[1].charges == D("82.25")
    assert total(fills) == D("156.46")


def test_dp_charge_is_taken_once_per_stock_per_day():
    day2, day3 = MONDAY + timedelta(days=1), MONDAY + timedelta(days=2)
    same_day = hold(SimulatedBroker(NO_SLIPPAGE), "delivery",
                    [(day2, 258, 100), (day2 + timedelta(hours=1), 258, 150)])
    two_days = hold(SimulatedBroker(NO_SLIPPAGE), "delivery", [(day2, 258, 100), (day3, 258, 150)])
    assert total(two_days) - total(same_day) == D("15.34")


def test_part_sold_today_and_the_rest_tomorrow_splits_the_entry_charge():
    fills = hold(SimulatedBroker(NO_SLIPPAGE), "delivery",
                 [(MONDAY + timedelta(hours=1), 258, 125), (MONDAY + timedelta(days=1), 258, 125)])
    assert fills[1].charge_adjustment == D("-23.94")      # half of 26.34 - 74.21
    assert fills[2].charge_adjustment == D("0")


def test_intraday_short_pays_stt_on_the_opening_sell():
    schedule = NO_SLIPPAGE.intraday
    assert schedule.round_trip_cost(250, D("258"), D("250"), "short") == D("67.71")


def test_estimate_includes_slippage_once_and_dp_for_delivery():
    intraday = SCHEDULES.intraday.estimated_cost(250, D("250"), D("258"), "long")
    delivery = SCHEDULES.delivery.estimated_cost(250, D("250"), D("258"), "long")
    assert abs(intraday - D("131.21")) <= D("0.05")
    assert abs(delivery - D("219.96")) <= D("0.05")


def test_slippage_must_match_between_schedules():
    from dataclasses import replace
    with pytest.raises(ValueError, match="slippage"):
        replace(SCHEDULES, delivery=replace(SCHEDULES.delivery, slippage_pct=D("0.1")))


def test_overnight_short_is_rejected():
    with pytest.raises(ValueError, match="overnight"):
        Signal("INFY", "breakout", "short", "swing", D("100"), D("105"), D("90"))
