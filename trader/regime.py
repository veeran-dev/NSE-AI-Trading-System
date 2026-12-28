from dataclasses import dataclass
from enum import Enum
from math import isfinite

import pandas as pd

from trader.indicators import adx, ema, top_percentile


class Regime(str, Enum):
    RISING = "rising"
    FALLING = "falling"
    SIDEWAYS = "sideways"
    VOLATILE = "volatile"


@dataclass(frozen=True)
class StrategyChoice:
    strategy: str
    size_factor: float


@dataclass(frozen=True)
class NoTrade:
    strategy: None = None
    size_factor: float = 0.0


def classify_regime(close, ema20, ema50, adx14, volatile=False):
    """Classify one market/stock snapshot in the documented rule order."""
    values = (close, ema20, ema50, adx14)
    if any(not isfinite(float(value)) for value in values):
        raise ValueError("close, moving averages, and ADX must be finite numbers")
    if not isinstance(volatile, bool):
        raise ValueError("volatile must be a boolean")
    if volatile:
        return Regime.VOLATILE
    if close > ema20 > ema50 and adx14 >= 20:
        return Regime.RISING
    if close < ema20 < ema50 and adx14 >= 20:
        return Regime.FALLING
    return Regime.SIDEWAYS


def classify_history(candles, volatility_metric, volatility_window=252):
    """Classify daily candles using VIX or ATR-percentile volatility input."""
    if "close" not in candles:
        raise ValueError("candles must contain close")
    metric = pd.to_numeric(volatility_metric, errors="raise").astype(float)
    if not candles.index.equals(metric.index):
        raise ValueError("volatility_metric index must match candles")

    close = pd.to_numeric(candles["close"], errors="raise").astype(float)
    fast = ema(close, 20)
    slow = ema(close, 50)
    trend_strength = adx(candles, 14)
    volatile = top_percentile(metric, window=volatility_window, percentile=0.9)
    regimes = pd.Series(index=candles.index, dtype=object)

    for position in range(len(candles)):
        inputs = (
            close.iloc[position],
            fast.iloc[position],
            slow.iloc[position],
            trend_strength.iloc[position],
            volatile.iloc[position],
        )
        if any(pd.isna(value) for value in inputs):
            continue
        regimes.iloc[position] = classify_regime(
            close=inputs[0],
            ema20=inputs[1],
            ema50=inputs[2],
            adx14=inputs[3],
            volatile=bool(inputs[4]),
        )
    return regimes


def choose_strategy(nifty, stock, volume_confirmed=False):
    """Map supported regime pairs to strategy and sizing; unsupported pairs skip."""
    nifty = Regime(nifty)
    stock = Regime(stock)
    if not isinstance(volume_confirmed, bool):
        raise ValueError("volume_confirmed must be a boolean")

    if Regime.VOLATILE in (nifty, stock):
        return NoTrade()
    if nifty is Regime.RISING and stock is Regime.RISING:
        return StrategyChoice("breakout", 1.0)
    if nifty is Regime.RISING and stock is Regime.SIDEWAYS:
        return StrategyChoice("mean_reversion", 0.5)
    if nifty is Regime.SIDEWAYS and stock is Regime.RISING:
        return StrategyChoice("breakout", 0.5) if volume_confirmed else NoTrade()
    if nifty is Regime.SIDEWAYS and stock is Regime.SIDEWAYS:
        return StrategyChoice("mean_reversion", 0.5)
    if nifty is Regime.FALLING and stock is Regime.RISING:
        return StrategyChoice("relative_strength", 0.5)

    # Falling/falling allows a short or a skip; default to no trade until a
    # separately approved intraday-short policy is specified.
    return NoTrade()
