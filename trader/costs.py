"""Dated intraday and delivery cost schedules, loaded from configuration."""
from dataclasses import dataclass, replace
from datetime import date
import json
from pathlib import Path
from typing import Optional, Union

from trader.brokers.base import TradingCosts


DEFAULT_COSTS_PATH = Path(__file__).resolve().parent.parent / "config" / "zerodha_costs.json"


@dataclass(frozen=True)
class CostSchedules:
    intraday: TradingCosts
    delivery: TradingCosts
    checked_on: Optional[date] = None

    def __post_init__(self):
        # Slippage is applied to the price before anyone knows how long the
        # position will be held, so it cannot depend on the schedule.
        if self.intraday.slippage_pct != self.delivery.slippage_pct:
            raise ValueError("intraday and delivery slippage must match")

    def for_product(self, product):
        if product not in {"intraday", "delivery"}:
            raise ValueError("product must be intraday or delivery")
        return self.intraday if product == "intraday" else self.delivery

    def with_slippage(self, slippage_pct):
        return replace(
            self,
            intraday=replace(self.intraday, slippage_pct=slippage_pct),
            delivery=replace(self.delivery, slippage_pct=slippage_pct),
        )


def as_schedules(costs):
    """Accept one TradingCosts for everything, or separate schedules."""
    if isinstance(costs, CostSchedules):
        return costs
    if isinstance(costs, TradingCosts):
        return CostSchedules(intraday=costs, delivery=costs)
    raise TypeError("costs must be a TradingCosts or CostSchedules instance")


def product_for(horizon):
    return "intraday" if horizon == "intraday" else "delivery"


def load_cost_schedules(path: Union[str, Path] = DEFAULT_COSTS_PATH) -> CostSchedules:
    raw = json.loads(Path(path).read_text())
    schedules = {
        name: TradingCosts(slippage_pct=raw["slippage_pct"], **raw[name])
        for name in ("intraday", "delivery")
    }
    return CostSchedules(checked_on=date.fromisoformat(raw["checked_on"]), **schedules)
