"""Account bookkeeping shared by risk checks, the journal and daily P&L."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from trader.brokers.base import Signal, decimal_value
from trader.costs import as_schedules, product_for
from trader.risk import AccountState, Limits, PendingEntry, TradeRequest, check_risk


ZERO = Decimal("0")
EXIT_REASONS = {"stop": "stop", "target": "target", "exit": "square_off"}


@dataclass
class PositionBook:
    position_id: str
    signal: Signal
    planned_risk: Decimal
    entry_price: Decimal
    entry_quantity: int
    open_quantity: int
    stop: Decimal
    opened_at: datetime
    gross_pnl: Decimal = ZERO
    costs: Decimal = ZERO
    closed_at: Optional[datetime] = None
    exit_reason: Optional[str] = None

    @property
    def direction(self):
        return 1 if self.signal.side == "long" else -1

    @property
    def open_risk(self):
        """Rupees lost if the stop is hit; zero once the stop locks in a profit."""
        return max(ZERO, (self.entry_price - self.stop) * self.direction) * self.open_quantity


@dataclass(frozen=True)
class DayResult:
    day: date
    realised: Decimal          # before charges, for quantity closed today
    costs: Decimal             # charges on every order filled today
    unrealised: Decimal
    closing_capital: Decimal
    trading_stopped: bool


class Portfolio:
    def __init__(self, starting_capital, daily_loss_limit_pct=Decimal("2")):
        self.starting_capital = decimal_value(starting_capital, "starting_capital")
        self.daily_loss_limit_pct = decimal_value(daily_loss_limit_pct, "daily_loss_limit_pct")
        self.cash_result = ZERO             # realised less costs, since the start
        self.open = {}
        self.closed = []
        self.entry_orders = {}              # client_order_id -> (signal, risk result)
        self.last_price = {}
        self.day = None
        self._day_realised = self._day_costs = ZERO
        self.day_capital = self.starting_capital

    def start_day(self, day):
        """Risk is sized on the capital at the start of the day, not mid-day."""
        self.day = day
        self._day_realised = self._day_costs = ZERO
        self.day_capital = self.starting_capital + self.cash_result

    def mark(self, symbol, price):
        self.last_price[symbol] = price

    def entry_placed(self, client_order_id, signal, result):
        self.entry_orders[client_order_id] = (signal, result)

    def entry_cancelled(self, client_order_id):
        self.entry_orders.pop(client_order_id, None)

    def apply_fill(self, fill):
        """Book a fill. Returns the position, which is closed if closed_at is set."""
        cost = fill.charges + fill.charge_adjustment
        self._day_costs += cost
        self.cash_result -= cost
        if fill.purpose == "entry":
            signal, result = self.entry_orders.pop(fill.client_order_id)
            book = PositionBook(
                position_id=fill.position_id,
                signal=signal,
                planned_risk=result.amount_at_risk,
                entry_price=fill.price,
                entry_quantity=fill.quantity,
                open_quantity=fill.quantity,
                stop=signal.stop_price,
                opened_at=fill.timestamp,
                costs=cost,
            )
            self.open[fill.position_id] = book
            return book

        book = self.open[fill.position_id]
        gross = (fill.price - book.entry_price) * book.direction * fill.quantity
        book.gross_pnl += gross
        book.costs += cost
        book.open_quantity -= fill.quantity
        self._day_realised += gross
        self.cash_result += gross
        if book.open_quantity == 0:
            book.closed_at = fill.timestamp
            book.exit_reason = EXIT_REASONS[fill.purpose]
            del self.open[fill.position_id]
            self.closed.append(book)
        return book

    @property
    def daily_loss(self):
        return max(ZERO, self._day_costs - self._day_realised)

    def unrealised(self):
        return sum(
            (
                (self.last_price.get(book.signal.symbol, book.entry_price) - book.entry_price)
                * book.direction
                * book.open_quantity
                for book in self.open.values()
            ),
            ZERO,
        )

    def day_result(self):
        unrealised = self.unrealised()
        limit = self.day_capital * self.daily_loss_limit_pct / 100
        return DayResult(
            day=self.day,
            realised=self._day_realised,
            costs=self._day_costs,
            unrealised=unrealised,
            closing_capital=self.starting_capital + self.cash_result + unrealised,
            trading_stopped=self.daily_loss >= limit,
        )

    def account_state(self, sectors):
        counts = {}
        for book in self.open.values():
            sector = sectors[book.signal.symbol]
            counts[sector] = counts.get(sector, 0) + 1
        return AccountState(
            capital=self.day_capital,
            daily_loss=self.daily_loss,
            open_risk=sum((book.open_risk for book in self.open.values()), ZERO),
            open_positions=len(self.open),
            sector_positions=counts,
            open_symbols=frozenset(book.signal.symbol for book in self.open.values()),
            pending_entries=tuple(
                PendingEntry(s.symbol, sectors[s.symbol], s.entry_price, s.stop_price, r.quantity)
                for s, r in self.entry_orders.values()
            ),
        )


class RiskGate:
    """The engine's check_signal: every entry goes through check_risk here."""

    def __init__(self, portfolio, settings, sectors, costs):
        self.portfolio = portfolio
        self.settings = dict(settings)
        self.sectors = dict(sectors)
        self.schedules = as_schedules(costs)

    def __call__(self, signal):
        if signal.symbol not in self.sectors:
            raise ValueError("no sector is known for {}".format(signal.symbol))
        schedule = self.schedules.for_product(product_for(signal.horizon))
        request = TradeRequest(
            symbol=signal.symbol,
            sector=self.sectors[signal.symbol],
            side=signal.side,
            entry=signal.entry_price,
            stop=signal.stop_price,
            target=signal.target_price,
            size_factor=signal.size_factor,
        )
        return check_risk(
            request,
            self.portfolio.account_state(self.sectors),
            Limits.from_settings(self.settings, signal.strategy),
            lambda quantity, r: schedule.estimated_cost(quantity, r.entry, r.target, r.side),
        )
