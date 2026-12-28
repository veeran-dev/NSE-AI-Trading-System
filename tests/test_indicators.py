import numpy as np
import pandas as pd
import pytest

from trader.indicators import adx, atr, ema, relative_volume, top_percentile


def test_ema_uses_recursive_exponential_average_after_warmup():
    values = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0])
    result = ema(values, 3)

    assert result.iloc[:2].isna().all()
    assert result.iloc[2] == pytest.approx(2.25)
    assert result.iloc[4] == pytest.approx(4.0625)


def test_atr_uses_true_range_and_wilder_smoothing():
    candles = pd.DataFrame(
        {
            "high": [10.0, 12.0, 13.0, 14.0],
            "low": [8.0, 9.0, 11.0, 12.0],
            "close": [9.0, 11.0, 12.0, 13.0],
        }
    )

    result = atr(candles, period=2)

    assert result.iloc[0] != result.iloc[0]
    assert result.iloc[1] == pytest.approx(2.5)
    assert result.iloc[2] == pytest.approx(2.25)
    assert result.iloc[3] == pytest.approx(2.125)


def test_adx_is_bounded_and_detects_persistent_uptrend():
    close = pd.Series(np.arange(1.0, 50.0))
    candles = pd.DataFrame(
        {"high": close + 1, "low": close - 1, "close": close}
    )

    result = adx(candles, period=5)

    assert result.iloc[:8].isna().all()
    assert result.iloc[8] == pytest.approx(100.0)
    assert result.dropna().between(0, 100).all()
    assert result.iloc[-1] == pytest.approx(100.0)


def test_relative_volume_compares_same_intraday_slot_only_to_prior_days():
    candles = pd.DataFrame(
        {
            "date": pd.to_datetime(
                [
                    "2026-01-01 09:15",
                    "2026-01-01 09:20",
                    "2026-01-02 09:15",
                    "2026-01-02 09:20",
                    "2026-01-03 09:15",
                    "2026-01-03 09:20",
                ]
            ),
            "volume": [100, 1000, 200, 2000, 300, 3000],
        }
    )

    result = relative_volume(candles, lookback=2)

    assert result.iloc[:4].isna().all()
    assert result.iloc[4] == pytest.approx(2.0)
    assert result.iloc[5] == pytest.approx(2.0)


def test_top_percentile_waits_for_a_full_history_window():
    values = pd.Series(range(1, 253), dtype=float)

    result = top_percentile(values, window=252, percentile=0.9)

    assert result.iloc[:251].isna().all()
    assert result.iloc[-1]


@pytest.mark.parametrize("period", [0, -1])
def test_indicators_reject_nonpositive_period(period):
    with pytest.raises(ValueError):
        ema(pd.Series([1.0, 2.0]), period)
