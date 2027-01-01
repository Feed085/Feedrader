from __future__ import annotations

from typing import Any

MIN_CANDLES = 5
FLAT_EMA_TOLERANCE = 1e-4


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN guard
        return None
    return num


def _normalize_candles(raw_candles: list[dict[str, Any]] | None) -> list[dict[str, float]]:
    if not raw_candles or not isinstance(raw_candles, list):
        return []
    out: list[dict[str, float]] = []
    for c in raw_candles:
        if not isinstance(c, dict):
            continue
        h = _to_float(c.get("high"))
        l = _to_float(c.get("low"))
        cl = _to_float(c.get("close"))
        if cl is None:
            continue
        if h is None:
            h = cl
        if l is None:
            l = cl
        out.append({"high": h, "low": l, "close": cl})
    return out


def _ema(values: list[float], period: int) -> float:
    k = 2.0 / (period + 1.0)
    ema_val = sum(values[:period]) / period
    for v in values[period:]:
        ema_val = v * k + ema_val * (1.0 - k)
    return ema_val


def _detect_swing_bias(candles: list[dict[str, float]], lookback: int = 2) -> str:
    n = len(candles)
    if n < lookback * 2 + 1:
        return "NEUTRAL"

    highs: list[float] = []
    lows: list[float] = []
    for i in range(lookback, n - lookback):
        h = candles[i]["high"]
        l = candles[i]["low"]
        if all(h > candles[i - k]["high"] and h >= candles[i + k]["high"] for k in range(1, lookback + 1)):
            highs.append(h)
        if all(l < candles[i - k]["low"] and l <= candles[i + k]["low"] for k in range(1, lookback + 1)):
            lows.append(l)

    if len(highs) >= 2 and len(lows) >= 2:
        if highs[-1] > highs[-2] and lows[-1] > lows[-2]:
            return "BULLISH"
        if highs[-1] < highs[-2] and lows[-1] < lows[-2]:
            return "BEARISH"
        return "NEUTRAL"

    return "NEUTRAL"


def _detect_tf_bias(
    raw_candles: list[dict[str, Any]] | None,
    *,
    ema_fast: int = 20,
    ema_slow: int = 50,
    swing_lookback: int = 2,
) -> str | None:
    candles = _normalize_candles(raw_candles)
    if len(candles) < MIN_CANDLES:
        return None

    closes = [c["close"] for c in candles]
    if len(closes) >= ema_slow:
        fast_val = _ema(closes, ema_fast)
        slow_val = _ema(closes, ema_slow)
        tol = abs(slow_val) * FLAT_EMA_TOLERANCE
        if abs(fast_val - slow_val) <= tol:
            return "NEUTRAL"
        return "BULLISH" if fast_val > slow_val else "BEARISH"

    return _detect_swing_bias(candles, lookback=swing_lookback)


def _score_tf(bias: str | None, expected: str, opposite: str, aligned_pts: int, neutral_pts: int) -> int:
    if bias == expected:
        return aligned_pts
    if bias == opposite:
        return 0
    return neutral_pts


def _insufficient_result(
    h4_bias: str | None = None,
    h1_bias: str | None = None,
    m15_bias: str | None = None,
    h4_available: bool = False,
) -> dict[str, Any]:
    return {
        "h4_bias": h4_bias,
        "h1_bias": h1_bias,
        "m15_bias": m15_bias,
        "h4_available": h4_available,
        "regime_score": 0,
        "regime_label": "INSUFFICIENT_DATA",
        "is_counter_trend_trap": False,
        "regime_passed": False,
    }


def evaluate_mtf_regime_alignment(
    direction: str | None,
    candles_h4: list[dict[str, Any]] | None = None,
    candles_h1: list[dict[str, Any]] | None = None,
    candles_m15: list[dict[str, Any]] | None = None,
    *,
    ema_fast: int = 20,
    ema_slow: int = 50,
    swing_lookback: int = 2,
) -> dict[str, Any]:
    """
    Read-only shadow scorer measuring H4/H1/M15 trend & regime alignment for a signal.
    Never raises on missing/insufficient/malformed candle data.
    """
    norm_dir = str(direction or "").strip().upper()
    if norm_dir not in ("BUY", "SELL"):
        return _insufficient_result()

    h4_bias = _detect_tf_bias(candles_h4, ema_fast=ema_fast, ema_slow=ema_slow, swing_lookback=swing_lookback)
    h1_bias = _detect_tf_bias(candles_h1, ema_fast=ema_fast, ema_slow=ema_slow, swing_lookback=swing_lookback)
    m15_bias = _detect_tf_bias(candles_m15, ema_fast=ema_fast, ema_slow=ema_slow, swing_lookback=swing_lookback)
    h4_available = h4_bias is not None

    if h4_bias is None and h1_bias is None and m15_bias is None:
        return _insufficient_result()

    expected = "BULLISH" if norm_dir == "BUY" else "BEARISH"
    opposite = "BEARISH" if norm_dir == "BUY" else "BULLISH"

    score = (
        _score_tf(h4_bias, expected, opposite, aligned_pts=45, neutral_pts=20)
        + _score_tf(h1_bias, expected, opposite, aligned_pts=35, neutral_pts=15)
        + _score_tf(m15_bias, expected, opposite, aligned_pts=20, neutral_pts=10)
    )

    is_counter_trend_trap = (h4_bias == opposite) or (h1_bias == opposite)
    neutral_count = sum(1 for b in (h4_bias, h1_bias, m15_bias) if b == "NEUTRAL")

    if is_counter_trend_trap:
        regime_label = "COUNTER_TREND_TRAP"
    elif neutral_count >= 2:
        regime_label = "RANGE_OR_CHOP"
    elif score >= 80:
        regime_label = "FULL_ALIGNMENT"
    else:
        regime_label = "PARTIAL_ALIGNMENT"

    regime_passed = bool(score >= 65 and regime_label != "COUNTER_TREND_TRAP")

    return {
        "h4_bias": h4_bias,
        "h1_bias": h1_bias,
        "m15_bias": m15_bias,
        "h4_available": h4_available,
        "regime_score": score,
        "regime_label": regime_label,
        "is_counter_trend_trap": is_counter_trend_trap,
        "regime_passed": regime_passed,
    }
