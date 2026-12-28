from math import isfinite

import pandas as pd


def _validate_period(period):
    if not isinstance(period, int) or period < 1:
        raise ValueError("period must be a positive integer")


def ema(values, period):
    """Exponential moving average with the first value after a full warm-up."""
    _validate_period(period)
    numeric = pd.to_numeric(values, errors="raise").astype(float)
    return numeric.ewm(span=period, adjust=False, min_periods=period).mean()


def _wilder(values, period):
    _validate_period(period)
    numeric = pd.to_numeric(values, errors="raise").astype(float)
    result = pd.Series(float("nan"), index=numeric.index, dtype=float)
    valid_positions = [position for position, value in enumerate(numeric) if pd.notna(value)]
    if len(valid_positions) < period:
        return result

    first_position = valid_positions[period - 1]
    seed_values = [numeric.iloc[position] for position in valid_positions[:period]]
    seed = sum(seed_values) / period
    result.iloc[first_position] = seed
    previous = seed
    for position in range(first_position + 1, len(numeric)):
        current = numeric.iloc[position]
        if pd.isna(current):
            continue
        previous = (previous * (period - 1) + current) / period
        result.iloc[position] = previous
    return result


def _true_range(candles):
    _require_columns(candles, {"high", "low", "close"})
    if candles.empty:
        return pd.Series(index=candles.index, dtype=float)
    high = pd.to_numeric(candles["high"], errors="raise").astype(float)
    low = pd.to_numeric(candles["low"], errors="raise").astype(float)
    close = pd.to_numeric(candles["close"], errors="raise").astype(float)
    previous_close = close.shift(1)
    ranges = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ],
        axis=1,
    )
    ranges.iloc[0, 1:] = float("nan")
    return ranges.max(axis=1)


def _require_columns(frame, required):
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError("candles missing required columns: {}".format(sorted(missing)))


def atr(candles, period=14):
    """Average true range using Wilder's smoothing."""
    _validate_period(period)
    return _wilder(_true_range(candles), period)


def adx(candles, period=14):
    """Average directional index using Wilder-smoothed directional movement."""
    _validate_period(period)
    _require_columns(candles, {"high", "low", "close"})
    high = pd.to_numeric(candles["high"], errors="raise").astype(float)
    low = pd.to_numeric(candles["low"], errors="raise").astype(float)
    upward = high.diff()
    downward = -low.diff()

    positive_dm = pd.Series(0.0, index=candles.index)
    negative_dm = pd.Series(0.0, index=candles.index)
    positive_dm.loc[(upward > downward) & (upward > 0)] = upward
    negative_dm.loc[(downward > upward) & (downward > 0)] = downward

    average_range = atr(candles, period)
    positive_di = 100 * _wilder(positive_dm, period) / average_range
    negative_di = 100 * _wilder(negative_dm, period) / average_range
    total = positive_di + negative_di
    dx = 100 * (positive_di - negative_di).abs() / total
    dx = dx.mask(total == 0, 0.0)
    return _wilder(dx, period)


def relative_volume(candles, lookback=20):
    """Volume divided by the prior same-time-of-day average, excluding today."""
    _validate_period(lookback)
    _require_columns(candles, {"date", "volume"})
    dates = pd.to_datetime(candles["date"], errors="raise")
    if dates.isna().any():
        raise ValueError("candle dates must not be missing")
    volume = pd.to_numeric(candles["volume"], errors="raise").astype(float)
    slots = dates.dt.time
    baseline = volume.groupby(slots, sort=False).transform(
        lambda observations: observations.shift(1).rolling(
            window=lookback, min_periods=lookback
        ).mean()
    )
    result = volume / baseline
    return result.where(baseline > 0)


def top_percentile(values, window=252, percentile=0.9):
    """Mark values at or above the rolling percentile, including the current day."""
    _validate_period(window)
    if not isfinite(float(percentile)) or not 0 < percentile < 1:
        raise ValueError("percentile must be greater than 0 and less than 1")
    numeric = pd.to_numeric(values, errors="raise").astype(float)
    threshold = numeric.rolling(window=window, min_periods=window).quantile(percentile)
    valid = numeric.notna() & threshold.notna()
    result = pd.Series(pd.NA, index=numeric.index, dtype="boolean")
    result.loc[valid] = numeric.loc[valid] >= threshold.loc[valid]
    return result
