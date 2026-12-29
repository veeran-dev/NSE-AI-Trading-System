from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
from typing import List, Optional, Protocol
from zoneinfo import ZoneInfo

from trader.data.stock_view import StockView


ZERO = Decimal("0")
CENT = Decimal("0.01")
IST = ZoneInfo("Asia/Kolkata")


def decimal_value(value, name, allow_zero=False):
    if isinstance(value, bool):
        raise ValueError("{} must be a finite decimal".format(name))
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("{} must be a finite decimal".format(name)) from exc
    if not result.is_finite() or (result < ZERO if allow_zero else result <= ZERO):
        qualifier = "nonnegative" if allow_zero else "positive"
        raise ValueError("{} must be a finite and {}".format(name, qualifier))
    return result


@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    symbol: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    def __post_init__(self):
        if not isinstance(self.timestamp, datetime) or self.timestamp.tzinfo is None:
            raise ValueError("candle timestamp must be timezone-aware")
        object.__setattr__(self, "timestamp", self.timestamp.astimezone(IST))
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("candle symbol is required")
        for name in ("open", "high", "low", "close"):
            object.__setattr__(
                self,
                name,
                decimal_value(getattr(self, name), name),
            )
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("candle high is below another OHLC price")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("candle low is above another OHLC price")
        object.__setattr__(self, "symbol", symbol)


@dataclass(frozen=True)
class Order:
    client_order_id: str
    symbol: str
    purpose: str
    side: str
    order_type: str
    quantity: int
    limit_price: Decimal
    trigger_price: Optional[Decimal] = None
    position_id: Optional[str] = None
    product: str = "intraday"

    def __post_init__(self):
        if self.product not in {"intraday", "delivery"}:
            raise ValueError("order product must be intraday or delivery")
        if not isinstance(self.client_order_id, str) or not re.fullmatch(
            r"[A-Za-z0-9]{1,20}", self.client_order_id
        ):
            raise ValueError("client_order_id must be 1-20 alphanumeric characters")
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("order symbol is required")
        purpose = self.purpose.strip().lower()
        if purpose not in {"entry", "stop", "target", "exit"}:
            raise ValueError("unsupported order purpose")
        side = self.side.strip().lower()
        if side not in {"buy", "sell"}:
            raise ValueError("order side must be buy or sell")
        order_type = self.order_type.strip().lower()
        if order_type not in {"limit", "stop_limit"}:
            raise ValueError("unsupported order type")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity < 1:
            raise ValueError("order quantity must be a positive integer")
        limit_price = decimal_value(self.limit_price, "limit_price")
        trigger_price = self.trigger_price
        if trigger_price is not None:
            trigger_price = decimal_value(trigger_price, "trigger_price")
        if order_type == "stop_limit" and trigger_price is None:
            raise ValueError("stop_limit orders require a trigger_price")
        if purpose == "stop" and order_type != "stop_limit":
            raise ValueError("stop orders must use stop_limit")
        if purpose == "target" and order_type != "limit":
            raise ValueError("target orders must use limit")
        if purpose in {"stop", "target", "exit"} and not self.position_id:
            raise ValueError("exit orders require a position_id")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "purpose", purpose)
        object.__setattr__(self, "side", side)
        object.__setattr__(self, "order_type", order_type)
        object.__setattr__(self, "limit_price", limit_price)
        object.__setattr__(self, "trigger_price", trigger_price)


@dataclass(frozen=True)
class BrokerOrder:
    order: Order
    broker_order_id: str
    status: str
    status_message: Optional[str] = None

    @property
    def client_order_id(self):
        return self.order.client_order_id

    @property
    def symbol(self):
        return self.order.symbol

    @property
    def purpose(self):
        return self.order.purpose

    @property
    def side(self):
        return self.order.side

    @property
    def order_type(self):
        return self.order.order_type

    @property
    def quantity(self):
        return self.order.quantity

    @property
    def limit_price(self):
        return self.order.limit_price

    @property
    def trigger_price(self):
        return self.order.trigger_price

    @property
    def position_id(self):
        return self.order.position_id


@dataclass(frozen=True)
class Fill:
    order_id: str
    client_order_id: str
    symbol: str
    purpose: str
    side: str
    quantity: int
    price: Decimal
    charges: Decimal
    timestamp: datetime
    sequence: int
    position_id: Optional[str] = None
    # Correction to the entry order's charges, booked on the exit, when the
    # position was not held for as long as its product assumed.
    charge_adjustment: Decimal = ZERO

    def __post_init__(self):
        if self.timestamp.tzinfo is None:
            raise ValueError("fill timestamp must be timezone-aware")
        object.__setattr__(self, "timestamp", self.timestamp.astimezone(IST))


@dataclass(frozen=True)
class BrokerPosition:
    position_id: str
    symbol: str
    side: str
    quantity: int
    average_entry: Decimal


@dataclass(frozen=True)
class TradingCosts:
    brokerage_per_order: Decimal
    stt_pct: Decimal
    exchange_fee_pct: Decimal
    gst_pct: Decimal
    stamp_duty_pct: Decimal
    sebi_fee_pct: Decimal
    slippage_pct: Decimal
    # Brokerage is min(brokerage_pct of turnover, brokerage_per_order).
    # Without a percentage it is the flat amount.
    brokerage_pct: Optional[Decimal] = None
    stt_buy_pct: Decimal = ZERO      # stt_pct is the sell side
    dp_charge: Decimal = ZERO        # per stock per delivery sell day, GST included

    def __post_init__(self):
        if self.brokerage_pct is not None:
            brokerage_pct = decimal_value(self.brokerage_pct, "brokerage_pct", allow_zero=True)
            if brokerage_pct > Decimal("100"):
                raise ValueError("brokerage_pct must not exceed 100")
            object.__setattr__(self, "brokerage_pct", brokerage_pct)
        object.__setattr__(
            self, "dp_charge", decimal_value(self.dp_charge, "dp_charge", allow_zero=True)
        )
        object.__setattr__(
            self,
            "brokerage_per_order",
            decimal_value(self.brokerage_per_order, "brokerage_per_order", allow_zero=True),
        )
        for name in (
            "stt_pct",
            "stt_buy_pct",
            "exchange_fee_pct",
            "gst_pct",
            "stamp_duty_pct",
            "sebi_fee_pct",
            "slippage_pct",
        ):
            value = decimal_value(getattr(self, name), name, allow_zero=True)
            if value > Decimal("100"):
                raise ValueError("{} must not exceed 100".format(name))
            object.__setattr__(self, name, value)
        if self.slippage_pct >= Decimal("100"):
            raise ValueError("slippage_pct must be less than 100")

    def adjust_price(self, price, side):
        price = decimal_value(price, "price")
        side = side.strip().lower()
        if side not in {"buy", "sell"}:
            raise ValueError("side must be buy or sell")
        adjustment = price * self.slippage_pct / Decimal("100")
        return price + adjustment if side == "buy" else price - adjustment

    def charges(self, quantity, price, side):
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValueError("quantity must be a positive integer")
        price = decimal_value(price, "price")
        side = side.strip().lower()
        if side not in {"buy", "sell"}:
            raise ValueError("side must be buy or sell")
        turnover = price * quantity
        exchange_fee = turnover * self.exchange_fee_pct / Decimal("100")
        sebi_fee = turnover * self.sebi_fee_pct / Decimal("100")
        stt_pct = self.stt_pct if side == "sell" else self.stt_buy_pct
        stt = turnover * stt_pct / Decimal("100")
        brokerage = self.brokerage_per_order
        if self.brokerage_pct is not None:
            brokerage = min(brokerage, turnover * self.brokerage_pct / Decimal("100"))
        stamp_duty = (
            turnover * self.stamp_duty_pct / Decimal("100")
            if side == "buy"
            else ZERO
        )
        taxable_fees = brokerage + exchange_fee + sebi_fee
        gst = taxable_fees * self.gst_pct / Decimal("100")
        total = brokerage + exchange_fee + sebi_fee + stt + stamp_duty + gst
        return total.quantize(CENT, rounding=ROUND_HALF_UP)

    def round_trip_cost(self, quantity, entry, target, position_side):
        if position_side not in {"long", "short"}:
            raise ValueError("position_side must be long or short")
        entry_side = "buy" if position_side == "long" else "sell"
        exit_side = "sell" if position_side == "long" else "buy"
        entry_fill = self.adjust_price(entry, entry_side)
        exit_fill = self.adjust_price(target, exit_side)
        return self.charges(quantity, entry_fill, entry_side) + self.charges(
            quantity, exit_fill, exit_side
        )

    def estimated_cost(self, quantity, entry, target, position_side):
        """Round-trip charges plus slippage in rupees, for the pre-trade check."""
        slippage = (
            (decimal_value(entry, "entry") + decimal_value(target, "target"))
            * quantity
            * self.slippage_pct
            / Decimal("100")
        )
        charges = self.round_trip_cost(quantity, entry, target, position_side)
        return (charges + self.dp_charge + slippage).quantize(CENT, rounding=ROUND_HALF_UP)


class Broker(Protocol):
    def place(self, order: Order) -> str:
        ...

    def modify(
        self,
        broker_order_id: str,
        limit_price: Decimal,
        trigger_price: Optional[Decimal],
    ) -> None:
        ...

    def cancel(self, broker_order_id: str) -> None:
        ...

    def orders(self) -> List[BrokerOrder]:
        ...

    def positions(self) -> List[BrokerPosition]:
        ...


@dataclass(frozen=True)
class Signal:
    symbol: str
    strategy: str
    side: str
    horizon: str
    entry_price: Decimal
    stop_price: Decimal
    target_price: Decimal
    size_factor: Decimal = Decimal("1")
    nifty_regime: str = "unknown"
    stock_regime: str = "unknown"

    def __post_init__(self):
        symbol = self.symbol.strip().upper()
        strategy = self.strategy.strip()
        side = self.side.strip().lower()
        horizon = self.horizon.strip().lower()
        if not symbol or not strategy:
            raise ValueError("signal symbol and strategy are required")
        if side not in {"long", "short"}:
            raise ValueError("signal side must be long or short")
        if horizon not in {"intraday", "swing", "long_term"}:
            raise ValueError("unsupported signal horizon")
        if side == "short" and horizon != "intraday":
            raise ValueError("cash-market shorts cannot be held overnight")
        size_factor = decimal_value(self.size_factor, "size_factor")
        if size_factor > 1:
            raise ValueError("size_factor must not exceed one")
        object.__setattr__(self, "size_factor", size_factor)
        entry = decimal_value(self.entry_price, "entry_price")
        stop = decimal_value(self.stop_price, "stop_price")
        target = decimal_value(self.target_price, "target_price")
        if side == "long" and not stop < entry < target:
            raise ValueError("long signal prices must satisfy stop < entry < target")
        if side == "short" and not target < entry < stop:
            raise ValueError("short signal prices must satisfy target < entry < stop")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "strategy", strategy)
        object.__setattr__(self, "side", side)
        object.__setattr__(self, "horizon", horizon)
        object.__setattr__(self, "entry_price", entry)
        object.__setattr__(self, "stop_price", stop)
        object.__setattr__(self, "target_price", target)


class Strategy(Protocol):
    name: str

    def signal(self, stock: StockView, now: datetime) -> Optional[Signal]:
        ...
