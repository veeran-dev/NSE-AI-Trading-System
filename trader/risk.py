from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Callable, Mapping, Tuple


ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


def _decimal(value, name):
    if isinstance(value, bool):
        raise ValueError("{} must be a finite decimal".format(name))
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("{} must be a finite decimal".format(name)) from exc
    if not result.is_finite():
        raise ValueError("{} must be a finite decimal".format(name))
    return result


def _positive(value, name):
    result = _decimal(value, name)
    if result <= ZERO:
        raise ValueError("{} must be greater than zero".format(name))
    return result


def _nonnegative(value, name):
    result = _decimal(value, name)
    if result < ZERO:
        raise ValueError("{} must not be negative".format(name))
    return result


def _positive_count(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("{} must be a positive integer".format(name))
    return value


def _setting_count(value, name):
    number = _positive(value, name)
    if number != number.to_integral_value():
        raise ValueError("{} must be an integer".format(name))
    return int(number)


def position_size(entry, stop, capital, risk_pct, size_factor, used_today,
                  max_position_pct=Decimal("33"),
                  daily_loss_limit_pct=Decimal("2")):
    """Return affordable whole shares under per-trade and daily risk limits."""
    entry = _positive(entry, "entry")
    stop = _positive(stop, "stop")
    capital = _positive(capital, "capital")
    risk_pct = _positive(risk_pct, "risk_pct")
    size_factor = _positive(size_factor, "size_factor")
    used_today = _nonnegative(used_today, "used_today")
    max_position_pct = _positive(max_position_pct, "max_position_pct")
    daily_loss_limit_pct = _positive(daily_loss_limit_pct, "daily_loss_limit_pct")
    if size_factor > 1:
        raise ValueError("size_factor must not exceed one")
    if risk_pct > ONE_HUNDRED:
        raise ValueError("risk_pct must not exceed 100")
    if max_position_pct > ONE_HUNDRED:
        raise ValueError("max_position_pct must not exceed 100")
    if daily_loss_limit_pct > ONE_HUNDRED:
        raise ValueError("daily_loss_limit_pct must not exceed 100")
    if entry == stop:
        raise ValueError("entry and stop must differ")

    risk_budget = capital * risk_pct / ONE_HUNDRED * size_factor
    daily_limit = capital * daily_loss_limit_pct / ONE_HUNDRED
    if used_today + risk_budget > daily_limit:
        return 0

    stop_distance = abs(entry - stop)
    by_risk = int(risk_budget / stop_distance)
    by_position_value = int(capital * max_position_pct / ONE_HUNDRED / entry)
    return min(by_risk, by_position_value)


@dataclass(frozen=True)
class Limits:
    risk_pct: Decimal
    daily_loss_limit_pct: Decimal
    max_open_positions: int
    max_position_pct: Decimal
    max_positions_per_sector: int
    min_target_stop_ratio: Decimal
    min_profit_cost_ratio: Decimal

    @classmethod
    def from_settings(cls, settings, strategy):
        """Build limits from the named values loaded from PostgreSQL settings."""
        if not isinstance(settings, Mapping):
            raise TypeError("settings must be a mapping of setting names to values")
        if not isinstance(strategy, str) or not strategy.strip():
            raise ValueError("strategy must be a nonempty string")
        strategy = strategy.strip().lower()
        setting_names = {
            "risk_pct": "risk_pct.{}".format(strategy),
            "daily_loss_limit_pct": "daily_loss_limit_pct",
            "max_open_positions": "max_open_positions",
            "max_position_pct": "max_position_pct",
            "max_positions_per_sector": "max_positions_per_sector",
            "min_target_stop_ratio": "min_target_stop_ratio",
            "min_profit_cost_ratio": "min_profit_cost_ratio",
        }
        missing = [name for name in setting_names.values() if name not in settings]
        if missing:
            raise ValueError("missing risk settings: {}".format(", ".join(missing)))
        values = {
            field_name: settings[setting_name]
            for field_name, setting_name in setting_names.items()
        }
        values["max_open_positions"] = _setting_count(
            values["max_open_positions"], "max_open_positions"
        )
        values["max_positions_per_sector"] = _setting_count(
            values["max_positions_per_sector"], "max_positions_per_sector"
        )
        return cls(**values)

    def __post_init__(self):
        for name in (
            "risk_pct",
            "daily_loss_limit_pct",
            "max_position_pct",
            "min_target_stop_ratio",
            "min_profit_cost_ratio",
        ):
            object.__setattr__(self, name, _positive(getattr(self, name), name))
        _positive_count(self.max_open_positions, "max_open_positions")
        _positive_count(self.max_positions_per_sector, "max_positions_per_sector")
        if self.risk_pct > ONE_HUNDRED or self.daily_loss_limit_pct > ONE_HUNDRED:
            raise ValueError("risk and daily loss percentages must not exceed 100")
        if self.max_position_pct > ONE_HUNDRED:
            raise ValueError("max_position_pct must not exceed 100")


@dataclass(frozen=True)
class TradeRequest:
    symbol: str
    sector: str
    side: str
    entry: Decimal
    stop: Decimal
    target: Decimal
    size_factor: Decimal = Decimal("1")

    def __post_init__(self):
        symbol = self.symbol.strip().upper()
        sector = self.sector.strip()
        side = self.side.strip().lower()
        if not symbol:
            raise ValueError("symbol is required")
        if not sector:
            raise ValueError("sector is required")
        if side not in {"long", "short"}:
            raise ValueError("side must be long or short")
        entry = _positive(self.entry, "entry")
        stop = _positive(self.stop, "stop")
        target = _positive(self.target, "target")
        size_factor = _positive(self.size_factor, "size_factor")
        if size_factor > 1:
            raise ValueError("size_factor must not exceed one")
        if side == "long" and not stop < entry < target:
            raise ValueError("long trade prices must satisfy stop < entry < target")
        if side == "short" and not target < entry < stop:
            raise ValueError("short trade prices must satisfy target < entry < stop")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "sector", sector)
        object.__setattr__(self, "side", side)
        object.__setattr__(self, "entry", entry)
        object.__setattr__(self, "stop", stop)
        object.__setattr__(self, "target", target)
        object.__setattr__(self, "size_factor", size_factor)


@dataclass(frozen=True)
class PendingEntry:
    symbol: str
    sector: str
    entry: Decimal
    stop: Decimal
    quantity: int

    def __post_init__(self):
        symbol = self.symbol.strip().upper()
        sector = self.sector.strip()
        if not symbol or not sector:
            raise ValueError("pending entry symbol and sector are required")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "sector", sector)
        object.__setattr__(self, "entry", _positive(self.entry, "entry"))
        object.__setattr__(self, "stop", _positive(self.stop, "stop"))
        _positive_count(self.quantity, "quantity")
        if self.entry == self.stop:
            raise ValueError("entry and stop must differ")


@dataclass(frozen=True)
class AccountState:
    capital: Decimal
    daily_loss: Decimal = ZERO
    open_risk: Decimal = ZERO
    open_positions: int = 0
    sector_positions: Mapping[str, int] = field(default_factory=dict)
    open_symbols: frozenset = frozenset()
    pending_entries: Tuple[PendingEntry, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "capital", _positive(self.capital, "capital"))
        object.__setattr__(self, "daily_loss", _nonnegative(self.daily_loss, "daily_loss"))
        object.__setattr__(self, "open_risk", _nonnegative(self.open_risk, "open_risk"))
        if isinstance(self.open_positions, bool) or not isinstance(self.open_positions, int) or self.open_positions < 0:
            raise ValueError("open_positions must be a nonnegative integer")
        if not isinstance(self.sector_positions, Mapping):
            raise TypeError("sector_positions must be a mapping")
        sectors = {}
        for sector, count in self.sector_positions.items():
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise ValueError("sector position counts must be nonnegative integers")
            sectors[sector] = count
        object.__setattr__(self, "sector_positions", sectors)
        if isinstance(self.open_symbols, str):
            raise TypeError("open_symbols must be a collection of symbols")
        try:
            symbols = frozenset(symbol.strip().upper() for symbol in self.open_symbols)
        except (AttributeError, TypeError) as exc:
            raise ValueError("open_symbols must contain strings") from exc
        object.__setattr__(self, "open_symbols", symbols)
        pending = tuple(self.pending_entries)
        if any(not isinstance(item, PendingEntry) for item in pending):
            raise TypeError("pending_entries must contain PendingEntry instances")
        if len({item.symbol for item in pending}) != len(pending):
            raise ValueError("pending entries must have unique symbols")
        object.__setattr__(self, "pending_entries", pending)


@dataclass(frozen=True)
class RiskResult:
    approved: bool
    quantity: int
    amount_at_risk: Decimal
    estimated_cost: Decimal
    risk_pct: Decimal
    failed_rules: Tuple[str, ...]


CostEstimator = Callable[[int, TradeRequest], Decimal]


def check_risk(request, account, limits, estimate_cost):
    """Check a new entry against settings and account state; this function is offline."""
    if not isinstance(request, TradeRequest):
        raise TypeError("request must be a TradeRequest")
    if not isinstance(account, AccountState):
        raise TypeError("account must be an AccountState")
    if not isinstance(limits, Limits):
        raise TypeError("limits must be a Limits instance")
    if not callable(estimate_cost):
        raise TypeError("estimate_cost must be callable")

    failed = []
    new_pending = tuple(
        item for item in account.pending_entries if item.symbol not in account.open_symbols
    )
    if account.open_positions + len(new_pending) >= limits.max_open_positions:
        failed.append("max_open_positions")
    sector_count = account.sector_positions.get(request.sector, 0) + sum(
        item.sector == request.sector for item in new_pending
    )
    if sector_count >= limits.max_positions_per_sector:
        failed.append("max_positions_per_sector")
    if request.symbol in account.open_symbols or any(
        item.symbol == request.symbol for item in account.pending_entries
    ):
        failed.append("duplicate_open_position")

    stop_distance = abs(request.entry - request.stop)
    reward_distance = abs(request.target - request.entry)
    if reward_distance / stop_distance < limits.min_target_stop_ratio:
        failed.append("target_stop_ratio")

    pending_risk = sum(
        (abs(item.entry - item.stop) * item.quantity for item in account.pending_entries),
        ZERO,
    )
    used_today = account.daily_loss + account.open_risk + pending_risk
    quantity = position_size(
        entry=request.entry,
        stop=request.stop,
        capital=account.capital,
        risk_pct=limits.risk_pct,
        size_factor=request.size_factor,
        used_today=used_today,
        max_position_pct=limits.max_position_pct,
        daily_loss_limit_pct=limits.daily_loss_limit_pct,
    )
    nominal_risk = (
        account.capital
        * limits.risk_pct
        / ONE_HUNDRED
        * request.size_factor
    )
    daily_limit = account.capital * limits.daily_loss_limit_pct / ONE_HUNDRED
    if used_today + nominal_risk > daily_limit:
        failed.append("daily_loss_limit")
    elif quantity == 0:
        failed.append("zero_quantity")

    amount_at_risk = stop_distance * quantity
    estimated_cost = ZERO
    if quantity > 0:
        estimated_cost = _positive(estimate_cost(quantity, request), "estimated_cost")
        estimated_profit = reward_distance * quantity
        if estimated_profit / estimated_cost < limits.min_profit_cost_ratio:
            failed.append("profit_cost_ratio")

    return RiskResult(
        approved=not failed and quantity > 0,
        quantity=quantity,
        amount_at_risk=amount_at_risk,
        estimated_cost=estimated_cost,
        risk_pct=limits.risk_pct * request.size_factor,
        failed_rules=tuple(failed),
    )
