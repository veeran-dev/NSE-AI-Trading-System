from dataclasses import replace
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional, Set

from trader.brokers.base import (
    CENT,
    BrokerOrder,
    BrokerPosition,
    Candle,
    Fill,
    Order,
    decimal_value,
)
from trader.costs import as_schedules


ZERO = Decimal("0")


class SimulatedBroker:
    """Deterministic, pessimistic broker for backtests and paper trading."""

    def __init__(self, costs, order_id_prefix=""):
        self.order_id_prefix = order_id_prefix
        as_schedules(costs)
        self.costs = costs
        self._sequence = 0
        self._next_order_number = 1
        self._orders = {}
        self._open_orders = {}
        self._changed_orders = {}
        self._entry_fills = {}
        self._dp_charged = set()
        self._submitted_sequence = {}
        self._positions = {}
        self._fills = []
        self._last_timestamp = {}

    def place(self, order):
        if not isinstance(order, Order):
            raise TypeError("order must be an Order instance")
        if order.client_order_id in self._orders:
            raise ValueError("client_order_id must be unique")
        if order.purpose == "entry":
            if order.symbol in self._positions:
                raise ValueError("an open position already exists for this symbol")
            if any(
                item.status == "open"
                and item.purpose == "entry"
                and item.symbol == order.symbol
                for item in self._open_orders.values()
            ):
                raise ValueError("an open entry order already exists for this symbol")
        else:
            position = self._position_by_id(order.position_id)
            if position.symbol != order.symbol:
                raise ValueError("exit order symbol does not match its position")
            expected_side = "sell" if position.side == "long" else "buy"
            if order.side != expected_side:
                raise ValueError("exit order side must reduce its position")
            if order.quantity > position.quantity:
                raise ValueError("exit quantity exceeds the open position")

        broker_order_id = "SIM{:08d}".format(self._next_order_number)
        self._next_order_number += 1
        self._save_order(BrokerOrder(
            order=order,
            broker_order_id=broker_order_id,
            status="open",
        ))
        self._submitted_sequence[order.client_order_id] = self._sequence
        return broker_order_id

    def modify(self, broker_order_id, limit_price, trigger_price):
        item = self._by_broker_id(broker_order_id)
        if item.status != "open":
            raise ValueError("only open orders can be modified")
        limit_price = decimal_value(limit_price, "limit_price")
        if trigger_price is not None:
            trigger_price = decimal_value(trigger_price, "trigger_price")
        updated = replace(
            item.order,
            limit_price=limit_price,
            trigger_price=trigger_price,
        )
        self._save_order(replace(item, order=updated))

    def cancel(self, broker_order_id):
        item = self._by_broker_id(broker_order_id)
        if item.status != "open":
            raise ValueError("only open orders can be cancelled")
        self._save_order(replace(item, status="cancelled"))

    def _save_order(self, item):
        key = item.client_order_id
        self._orders[key] = item
        self._changed_orders[key] = item
        if item.status == "open":
            self._open_orders[key] = item
        else:
            self._open_orders.pop(key, None)

    def orders(self):
        return list(self._orders.values())

    def open_orders(self):
        return list(self._open_orders.values())

    def drain_order_changes(self):
        """Orders created or changed since the last call, oldest change first."""
        changed = list(self._changed_orders.values())
        self._changed_orders = {}
        return changed

    def positions(self):
        return list(self._positions.values())

    @property
    def fills(self):
        return list(self._fills)

    def process_candle(self, candle):
        if not isinstance(candle, Candle):
            raise TypeError("candle must be a Candle instance")
        last = self._last_timestamp.get(candle.symbol)
        if last is not None and candle.timestamp <= last:
            raise ValueError("candle timestamps must increase for each symbol")
        self._last_timestamp[candle.symbol] = candle.timestamp
        self._sequence += 1

        eligible = [
            item
            for item in self._open_orders.values()
            if item.symbol == candle.symbol
            and self._submitted_sequence[item.client_order_id] < self._sequence
        ]
        triggered_stops = {
            item.position_id
            for item in eligible
            if item.purpose == "stop" and self._stop_triggered(item, candle)
        }
        priority = {"stop": 0, "exit": 1, "target": 2, "entry": 3}
        eligible.sort(key=lambda item: (priority[item.purpose], self._submitted_sequence[item.client_order_id]))

        new_fills = []
        for item in eligible:
            if item.client_order_id not in self._open_orders:
                continue
            item = self._open_orders[item.client_order_id]
            if item.purpose == "target" and item.position_id in triggered_stops:
                continue
            base_price = self._fill_price(item, candle)
            if base_price is None:
                continue

            new_fills.append(self._execute_fill(item, base_price, candle.timestamp))
        return new_fills

    def process_entry_stop(self, position_id, candle):
        """Check the newly opened position's stop, but not its target, on entry."""
        position = self._position_by_id(position_id)
        if candle.symbol != position.symbol or self._last_timestamp.get(candle.symbol) != candle.timestamp:
            raise ValueError("entry stop must use the current candle for the position")
        stop = next(
            item for item in self._open_orders.values()
            if item.position_id == position_id and item.purpose == "stop" and item.status == "open"
        )
        if not self._stop_triggered(stop, candle):
            return None
        if stop.side == "sell":
            price = min(candle.open, stop.trigger_price)
        else:
            price = max(candle.open, stop.trigger_price)
        return self._execute_fill(stop, price, candle.timestamp)

    def _execute_fill(self, item, base_price, timestamp):
        fill_price = as_schedules(self.costs).intraday.adjust_price(base_price, item.side)
        charges, adjustment = self._charges(item, fill_price, timestamp)
        fill = Fill(
            order_id=item.broker_order_id,
            client_order_id=item.client_order_id,
            symbol=item.symbol,
            purpose=item.purpose,
            side=item.side,
            quantity=item.quantity,
            price=fill_price,
            charges=charges,
            timestamp=timestamp,
            sequence=self._sequence,
            position_id=item.position_id or self._position_id(item.broker_order_id),
            charge_adjustment=adjustment,
        )
        self._save_order(replace(item, status="filled"))
        if item.purpose == "entry":
            self._open_position(item, fill)
        else:
            self._close_position(item, fill)
        self._fills.append(fill)
        return fill

    def square_off(self, position_id, price, timestamp):
        """Close a position at a known market price and cancel its other exits."""
        position = self._position_by_id(position_id)
        if timestamp.tzinfo is None:
            raise ValueError("square-off timestamp must be timezone-aware")
        price = decimal_value(price, "price")
        side = "sell" if position.side == "long" else "buy"
        client_order_id = "{}X{:08d}".format(self.order_id_prefix, self._next_order_number)
        order = Order(
            client_order_id=client_order_id,
            symbol=position.symbol,
            purpose="exit",
            side=side,
            order_type="limit",
            quantity=position.quantity,
            limit_price=price,
            position_id=position.position_id,
            product=self._entry_fills[position_id][1],
        )
        broker_order_id = "SIM{:08d}".format(self._next_order_number)
        self._next_order_number += 1
        fill_price = as_schedules(self.costs).intraday.adjust_price(price, side)
        charges, adjustment = self._charges(order, fill_price, timestamp)
        fill = Fill(
            order_id=broker_order_id,
            client_order_id=client_order_id,
            symbol=position.symbol,
            purpose="exit",
            side=side,
            quantity=position.quantity,
            price=fill_price,
            charges=charges,
            timestamp=timestamp,
            sequence=self._sequence + 1,
            position_id=position.position_id,
            charge_adjustment=adjustment,
        )
        self._save_order(BrokerOrder(
            order=order,
            broker_order_id=broker_order_id,
            status="filled",
        ))
        self._submitted_sequence[client_order_id] = self._sequence + 1
        self._close_position(order, fill)
        self._fills.append(fill)
        return fill

    @staticmethod
    def _position_id(broker_order_id):
        return "SIMPOS{}".format(broker_order_id)

    def _charges(self, item, price, timestamp):
        """Charges for this order, and any correction to the entry's charges.

        An entry is charged by its product. The exit shows how long the
        position was really held: closed the same day is intraday, held
        overnight is delivery.
        """
        schedules = as_schedules(self.costs)
        if item.purpose == "entry":
            product = item.order.product
            return schedules.for_product(product).charges(item.quantity, price, item.side), ZERO

        entry, entry_product = self._entry_fills[item.position_id]
        day = timestamp.astimezone(entry.timestamp.tzinfo).date()
        held = "intraday" if day == entry.timestamp.date() else "delivery"
        schedule = schedules.for_product(held)
        charges = schedule.charges(item.quantity, price, item.side)
        if held == "delivery" and item.side == "sell" and schedule.dp_charge:
            if (item.symbol, day) not in self._dp_charged:
                self._dp_charged.add((item.symbol, day))
                charges += schedule.dp_charge
        if held == entry_product:
            return charges, ZERO
        correction = schedule.charges(entry.quantity, entry.price, entry.side) - entry.charges
        share = correction * item.quantity / entry.quantity
        return charges, share.quantize(CENT, rounding=ROUND_HALF_UP)

    def _by_broker_id(self, broker_order_id):
        for item in self._orders.values():
            if item.broker_order_id == broker_order_id:
                return item
        raise KeyError("unknown broker order id: {}".format(broker_order_id))

    def _position_by_id(self, position_id):
        for position in self._positions.values():
            if position.position_id == position_id:
                return position
        raise ValueError("unknown open position: {}".format(position_id))

    @staticmethod
    def _stop_triggered(item, candle):
        trigger = item.trigger_price
        if item.side == "sell":
            return candle.open <= trigger or candle.low <= trigger
        return candle.open >= trigger or candle.high >= trigger

    @staticmethod
    def _fill_price(item, candle):
        if item.purpose == "stop":
            trigger = item.trigger_price
            if item.side == "sell":
                if candle.open <= trigger:
                    return candle.open
                if candle.low <= trigger and candle.low < item.limit_price:
                    return candle.open if candle.open < item.limit_price else item.limit_price
            else:
                if candle.open >= trigger:
                    return candle.open
                if candle.high >= trigger and candle.high > item.limit_price:
                    return candle.open if candle.open > item.limit_price else item.limit_price
            return None

        if item.side == "buy" and candle.low < item.limit_price:
            return candle.open if candle.open < item.limit_price else item.limit_price
        if item.side == "sell" and candle.high > item.limit_price:
            return candle.open if candle.open > item.limit_price else item.limit_price
        return None

    def _open_position(self, item, fill):
        if item.symbol in self._positions:
            raise RuntimeError("simulated broker cannot open a duplicate symbol position")
        side = "long" if item.side == "buy" else "short"
        position = BrokerPosition(
            position_id=self._position_id(item.broker_order_id),
            symbol=item.symbol,
            side=side,
            quantity=fill.quantity,
            average_entry=fill.price,
        )
        self._positions[item.symbol] = position
        self._entry_fills[position.position_id] = (fill, item.order.product)

    def _close_position(self, item, fill):
        position = self._position_by_id(item.position_id)
        if fill.quantity > position.quantity:
            raise RuntimeError("simulated exit exceeds open position quantity")
        remaining = position.quantity - fill.quantity
        if remaining:
            self._positions[position.symbol] = replace(position, quantity=remaining)
        else:
            del self._positions[position.symbol]
            del self._entry_fills[position.position_id]
        self._synchronize_exit_orders(position.position_id, remaining, item.client_order_id)

    def _synchronize_exit_orders(self, position_id, remaining, filled_client_order_id):
        for client_id, item in list(self._open_orders.items()):
            if (
                client_id == filled_client_order_id
                or item.position_id != position_id
                or item.purpose not in {"stop", "target", "exit"}
            ):
                continue
            if remaining == 0:
                self._save_order(replace(item, status="cancelled"))
            elif item.quantity > remaining:
                self._save_order(replace(
                    item,
                    order=replace(item.order, quantity=remaining),
                ))
