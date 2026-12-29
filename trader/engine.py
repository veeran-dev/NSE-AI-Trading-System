from dataclasses import dataclass
from datetime import time
from itertools import groupby
from typing import Tuple

from trader.brokers.base import Fill, Order, Signal
from trader.brokers.simulated import SimulatedBroker
from trader.costs import product_for
from trader.risk import RiskResult


INTRADAY_ENTRY_CUTOFF = time(14, 30)
INTRADAY_SQUARE_OFF = time(15, 0)


@dataclass(frozen=True)
class EngineResult:
    fills: Tuple[Fill, ...]
    decisions: Tuple[Tuple[Signal, RiskResult], ...]


class BacktestEngine:
    """Sequential rules engine for historical candles and simulated execution."""

    def __init__(
        self,
        broker,
        signal_for,
        check_signal,
        entry_allowed=None,
        on_decision=None,
        on_fill=None,
        portfolio=None,
        store=None,
        order_id_prefix="",
    ):
        if not isinstance(broker, SimulatedBroker):
            raise TypeError("BacktestEngine requires a SimulatedBroker")
        if not callable(signal_for) or not callable(check_signal):
            raise TypeError("signal_for and check_signal must be callable")
        if entry_allowed is not None and not callable(entry_allowed):
            raise TypeError("entry_allowed must be callable")
        if on_decision is not None and not callable(on_decision):
            raise TypeError("on_decision must be callable")
        if on_fill is not None and not callable(on_fill):
            raise TypeError("on_fill must be callable")
        if store is not None and portfolio is None:
            raise ValueError("a store needs a portfolio")
        self.broker = broker
        self.signal_for = signal_for
        self.check_signal = check_signal
        self.entry_allowed = entry_allowed or (lambda _timestamp: True)
        self.on_decision = on_decision or (lambda _signal, _result: None)
        self.on_fill = on_fill or (lambda _fill: None)
        self.portfolio = portfolio
        self.store = store
        self.order_id_prefix = order_id_prefix
        self._order_number = 0
        self._entry_signals = {}
        self._position_signals = {}

    def run(self, candles):
        fills = []
        decisions = []
        previous_day = None
        for day, group in groupby(candles, key=lambda item: item.timestamp.date()):
            if previous_day is not None and day <= previous_day:
                raise ValueError("candle trading days must increase")
            previous_day = day
            day_candles = list(group)
            if self.portfolio is not None:
                self.portfolio.start_day(day)
            last_by_symbol = {item.symbol: index for index, item in enumerate(day_candles)}
            for index, candle in enumerate(day_candles):
                self._process_candle(candle, fills, decisions)
                if last_by_symbol[candle.symbol] == index:
                    # Unfilled entries are day orders, whatever their horizon.
                    self._cancel_entries(candle.symbol)
                    for position in list(self.broker.positions()):
                        signal = self._position_signals.get(position.position_id)
                        if position.symbol == candle.symbol and signal is not None and signal.horizon == "intraday":
                            fill = self.broker.square_off(position.position_id, candle.close, candle.timestamp)
                            self._book_fill(fill, fills)
                    self._record_order_changes(candle.timestamp)
            if self.store is not None:
                self.store.day_end(self.portfolio.day_result())

        return EngineResult(tuple(fills), tuple(decisions))

    def _process_candle(self, candle, fills, decisions):
        candle_fills = []
        if candle.timestamp.timetz().replace(tzinfo=None) >= INTRADAY_ENTRY_CUTOFF:
            self._cancel_entries(intraday_only=True)
        if candle.timestamp.timetz().replace(tzinfo=None) >= INTRADAY_SQUARE_OFF:
            for position in list(self.broker.positions()):
                if position.symbol != candle.symbol:
                    continue
                signal = self._position_signals.get(position.position_id)
                if signal is not None and signal.horizon == "intraday":
                    candle_fills.append(self.broker.square_off(position.position_id, candle.open, candle.timestamp))
        candle_fills.extend(self.broker.process_candle(candle))
        closed_symbols = set()
        for fill in candle_fills:
            self._book_fill(fill, fills)
            if fill.purpose != "entry":
                closed_symbols.add(fill.symbol)
                continue
            position_id = self._protect_entry(fill)
            stop_fill = self.broker.process_entry_stop(position_id, candle)
            if stop_fill is not None:
                closed_symbols.add(stop_fill.symbol)
                self._book_fill(stop_fill, fills)
        self._record_order_changes(candle.timestamp)
        if self.portfolio is not None:
            self.portfolio.mark(candle.symbol, candle.close)

        if candle.symbol in closed_symbols or not self.entry_allowed(candle.timestamp):
            return
        if self._has_position_or_entry(candle.symbol):
            return
        signal = self.signal_for(candle)
        if signal is None:
            return
        if not isinstance(signal, Signal):
            raise TypeError("signal_for must return Signal or None")
        if signal.symbol != candle.symbol:
            raise ValueError("signal symbol must match the current candle")
        if signal.horizon == "intraday" and candle.timestamp.timetz().replace(tzinfo=None) >= INTRADAY_ENTRY_CUTOFF:
            return
        result = self.check_signal(signal)
        if not isinstance(result, RiskResult):
            raise TypeError("check_signal must return a RiskResult")
        decisions.append((signal, result))
        if self.store is not None:
            self.store.decision(signal, result, candle.timestamp)
        self.on_decision(signal, result)
        if not result.approved:
            return
        quantity = result.quantity
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValueError("an approved risk result must include a positive quantity")
        order = self._entry_order(signal, quantity)
        if self.portfolio is not None:
            self.portfolio.entry_placed(order.client_order_id, signal, result)
        self._place(order, candle.timestamp)
        self._record_order_changes(candle.timestamp)

    def _place(self, order, timestamp):
        """The order is saved before the broker sees it."""
        if self.store is not None:
            self.store.order_created(order, timestamp)
        self.broker.place(order)

    def _book_fill(self, fill, fills):
        fills.append(fill)
        if self.portfolio is not None:
            # The broker's own square-off order must be saved before its fill.
            self._record_order_changes(fill.timestamp)
            book = self.portfolio.apply_fill(fill)
            if self.store is not None:
                self.store.fill(fill, book)
        self.on_fill(fill)

    def _record_order_changes(self, timestamp):
        changes = self.broker.drain_order_changes()
        if self.store is not None:
            for item in changes:
                self.store.order_changed(item, timestamp)

    def _cancel_entries(self, symbol=None, intraday_only=False):
        for order in self.broker.open_orders():
            signal = self._entry_signals.get(order.client_order_id)
            if (
                order.purpose == "entry"
                and (symbol is None or order.symbol == symbol)
                and signal is not None
                and (not intraday_only or signal.horizon == "intraday")
            ):
                self.broker.cancel(order.broker_order_id)
                if self.portfolio is not None:
                    self.portfolio.entry_cancelled(order.client_order_id)

    def _has_position_or_entry(self, symbol):
        if any(position.symbol == symbol for position in self.broker.positions()):
            return True
        return any(
            order.symbol == symbol and order.purpose == "entry"
            for order in self.broker.open_orders()
        )

    def _protect_entry(self, fill):
        position = next(
            (item for item in self.broker.positions() if item.symbol == fill.symbol),
            None,
        )
        if position is None:
            raise RuntimeError("entry fill did not create a simulated position")
        signal = self._signal_for_entry(fill.client_order_id)
        self._position_signals[position.position_id] = signal
        side = "sell" if position.side == "long" else "buy"
        stop_order = Order(
            client_order_id=self._new_order_id("S"),
            symbol=position.symbol,
            purpose="stop",
            side=side,
            order_type="stop_limit",
            quantity=position.quantity,
            limit_price=signal.stop_price,
            trigger_price=signal.stop_price,
            position_id=position.position_id,
            product=product_for(signal.horizon),
        )
        target_order = Order(
            client_order_id=self._new_order_id("T"),
            symbol=position.symbol,
            purpose="target",
            side=side,
            order_type="limit",
            quantity=position.quantity,
            limit_price=signal.target_price,
            position_id=position.position_id,
            product=product_for(signal.horizon),
        )
        self._place(stop_order, fill.timestamp)
        self._place(target_order, fill.timestamp)
        return position.position_id

    def _signal_for_entry(self, client_order_id):
        signal = self._entry_signals.get(client_order_id)
        if signal is None:
            raise RuntimeError("entry fill has no corresponding signal")
        return signal

    def _entry_order(self, signal, quantity):
        side = "buy" if signal.side == "long" else "sell"
        order = Order(
            client_order_id=self._new_order_id("E"),
            symbol=signal.symbol,
            purpose="entry",
            side=side,
            order_type="limit",
            quantity=quantity,
            limit_price=signal.entry_price,
            product=product_for(signal.horizon),
        )
        self._entry_signals[order.client_order_id] = signal
        return order

    def _new_order_id(self, prefix):
        self._order_number += 1
        width = 15 if not self.order_id_prefix else 9
        if self._order_number >= 10 ** width:
            raise OverflowError("simulated order ID space exhausted")
        return "{}{}{:0{}d}".format(self.order_id_prefix, prefix, self._order_number, width)
