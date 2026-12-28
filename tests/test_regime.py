import pytest
import pandas as pd

from trader.regime import Regime, classify_history, classify_regime, choose_strategy


@pytest.mark.parametrize(
    ("close", "ema20", "ema50", "adx", "volatile", "expected"),
    [
        (110, 105, 100, 20, False, Regime.RISING),
        (110, 105, 100, 19.99, False, Regime.SIDEWAYS),
        (90, 95, 100, 20, False, Regime.FALLING),
        (90, 95, 100, 18, False, Regime.SIDEWAYS),
        (110, 105, 100, 50, True, Regime.VOLATILE),
        (90, 95, 100, 50, True, Regime.VOLATILE),
    ],
)
def test_regime_rule_order_and_thresholds(
    close, ema20, ema50, adx, volatile, expected
):
    assert classify_regime(close, ema20, ema50, adx, volatile) is expected


def test_classify_history_waits_for_all_252_volatility_observations():
    close = pd.Series(range(1, 253), dtype=float)
    candles = pd.DataFrame(
        {"high": close + 1, "low": close - 1, "close": close}
    )
    volatility = pd.Series([1.0] * 251 + [10.0])

    result = classify_history(candles, volatility)

    assert result.iloc[:251].isna().all()
    assert result.iloc[-1] is Regime.VOLATILE or result.iloc[-1] == Regime.VOLATILE


def test_classify_history_rejects_misaligned_volatility_data():
    candles = pd.DataFrame(
        {"high": [2.0], "low": [0.0], "close": [1.0]},
        index=[1],
    )
    volatility = pd.Series([1.0], index=[2])

    with pytest.raises(ValueError, match="index must match"):
        classify_history(candles, volatility, volatility_window=1)


@pytest.mark.parametrize(
    ("nifty", "stock", "volume_confirmed", "expected"),
    [
        (Regime.RISING, Regime.RISING, False, ("breakout", 1.0)),
        (Regime.RISING, Regime.SIDEWAYS, False, ("mean_reversion", 0.5)),
        (Regime.SIDEWAYS, Regime.RISING, False, (None, 0.0)),
        (Regime.SIDEWAYS, Regime.RISING, True, ("breakout", 0.5)),
        (Regime.SIDEWAYS, Regime.SIDEWAYS, False, ("mean_reversion", 0.5)),
        (Regime.FALLING, Regime.RISING, False, ("relative_strength", 0.5)),
        (Regime.FALLING, Regime.FALLING, False, (None, 0.0)),
        (Regime.VOLATILE, Regime.RISING, True, (None, 0.0)),
        (Regime.RISING, Regime.VOLATILE, True, (None, 0.0)),
        (Regime.RISING, Regime.FALLING, False, (None, 0.0)),
    ],
)
def test_regime_pair_strategy_selection(
    nifty, stock, volume_confirmed, expected
):
    selection = choose_strategy(nifty, stock, volume_confirmed)
    assert (selection.strategy, selection.size_factor) == expected
