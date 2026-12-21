from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

try:
    import MetaTrader5 as mt5  # type: ignore
except ImportError:
    mt5 = None  # type: ignore


def _timeframe_constant(label: str) -> Any:
    if mt5 is None:
        return None
    mapping = {
        "M5": mt5.TIMEFRAME_M5,
        "M15": mt5.TIMEFRAME_M15,
        "H1": mt5.TIMEFRAME_H1,
    }
    return mapping.get(label.upper(), mt5.TIMEFRAME_M5)


def is_market_open(now_utc: datetime | None = None) -> bool:
    """Return True during standard XAUUSD/Forex market hours (Sun 22:00 UTC - Fri 22:00 UTC)."""
    dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    wd = dt.weekday()  # Mon=0 .. Sun=6
    if wd == 5:  # Saturday
        return False
    if wd == 6 and dt.hour < 22:  # Sunday before open
        return False
    if wd == 4 and dt.hour >= 22:  # Friday after close
        return False
    return True


def fetch_mt5_candles(
    symbol: str = "XAUUSD",
    timeframe_label: str = "M5",
    count: int = 120,
) -> list[dict[str, Any]] | None:
    """Fetch OHLC candles from local MT5 terminal as normalized UTC dicts."""
    if mt5 is None:
        return None
    from backend.mt5_sync import _initialize_mt5

    ok, _ = _initialize_mt5()
    if not ok:
        return None
    try:
        mt5.symbol_select(symbol, True)
        tf = _timeframe_constant(timeframe_label)
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, int(count))
        if rates is None or len(rates) == 0:
            return None
        out: list[dict[str, Any]] = []
        for r in rates:
            dt_utc = datetime.fromtimestamp(int(r["time"]), tz=timezone.utc)
            out.append(
                {
                    "time": dt_utc.isoformat(),
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "tick_volume": int(r["tick_volume"]),
                }
            )
        return out
    finally:
        mt5.shutdown()


def fetch_mt5_bundle(symbol: str = "XAUUSD") -> dict[str, list[dict[str, Any]]] | None:
    """Fetch M5, M15, and H1 candles in a single MT5 session."""
    if mt5 is None:
        return None
    from backend.mt5_sync import _initialize_mt5

    ok, _ = _initialize_mt5()
    if not ok:
        return None
    try:
        mt5.symbol_select(symbol, True)
        bundle: dict[str, list[dict[str, Any]]] = {}
        for label, cnt in (("M5", 350), ("M15", 160), ("H1", 120)):
            tf = _timeframe_constant(label)
            rates = mt5.copy_rates_from_pos(symbol, tf, 0, cnt)
            if rates is None or len(rates) == 0:
                return None
            bundle[label] = [
                {
                    "time": datetime.fromtimestamp(int(r["time"]), tz=timezone.utc).isoformat(),
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "tick_volume": int(r["tick_volume"]),
                }
                for r in rates
            ]
        return bundle
    finally:
        mt5.shutdown()


def find_swings(candles: list[dict[str, Any]], lookback: int = 2) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Identify pivot Swing Highs and Swing Lows."""
    highs: list[dict[str, Any]] = []
    lows: list[dict[str, Any]] = []
    n = len(candles)
    if n < lookback * 2 + 1:
        return highs, lows

    for i in range(lookback, n - lookback):
        h = candles[i]["high"]
        l = candles[i]["low"]
        is_sh = all(h > candles[i - k]["high"] and h >= candles[i + k]["high"] for k in range(1, lookback + 1))
        is_sl = all(l < candles[i - k]["low"] and l <= candles[i + k]["low"] for k in range(1, lookback + 1))
        if is_sh:
            highs.append({"index": i, "price": h, "time": candles[i]["time"]})
        if is_sl:
            lows.append({"index": i, "price": l, "time": candles[i]["time"]})
    return highs, lows


def detect_trend(candles: list[dict[str, Any]], lookback: int = 2) -> str:
    """Return BULLISH (HH/HL), BEARISH (LH/LL), or RANGE."""
    highs, lows = find_swings(candles, lookback=lookback)
    if len(highs) < 2 or len(lows) < 2:
        return "RANGE"
    last_h, prev_h = highs[-1]["price"], highs[-2]["price"]
    last_l, prev_l = lows[-1]["price"], lows[-2]["price"]
    if last_h > prev_h and last_l > prev_l:
        return "BULLISH"
    if last_h < prev_h and last_l < prev_l:
        return "BEARISH"
    return "RANGE"


def calculate_atr(candles: list[dict[str, Any]], period: int = 14) -> float:
    """Compute simple Average True Range over the last `period` candles."""
    if len(candles) < 2:
        return 0.0
    trs: list[float] = []
    for i in range(1, len(candles)):
        h = candles[i]["high"]
        l = candles[i]["low"]
        prev_c = candles[i - 1]["close"]
        trs.append(max(h - l, abs(h - prev_c), abs(l - prev_c)))
    window = trs[-period:]
    return round(sum(window) / len(window), 4) if window else 0.0


def detect_unmitigated_fvgs(candles: list[dict[str, Any]], max_age: int = 40) -> list[dict[str, Any]]:
    """
    Detect 3-candle Bullish and Bearish Fair Value Gaps that have not yet been invalidated
    (closed through completely).
    """
    n = len(candles)
    if n < 3:
        return []
    start_idx = max(2, n - max_age)
    fvgs: list[dict[str, Any]] = []

    for i in range(start_idx, n):
        c0 = candles[i - 2]
        c2 = candles[i]

        # Bullish FVG: candle[i-2].high < candle[i].low
        if c0["high"] < c2["low"]:
            low_bound = c0["high"]
            high_bound = c2["low"]
            mitigated = any(candles[j]["close"] < low_bound for j in range(i + 1, n))
            if not mitigated:
                fvgs.append(
                    {
                        "direction": "BUY",
                        "index": i,
                        "time": c2["time"],
                        "low": round(low_bound, 4),
                        "high": round(high_bound, 4),
                        "size": round(high_bound - low_bound, 4),
                    }
                )

        # Bearish FVG: candle[i-2].low > candle[i].high
        elif c0["low"] > c2["high"]:
            low_bound = c2["high"]
            high_bound = c0["low"]
            mitigated = any(candles[j]["close"] > high_bound for j in range(i + 1, n))
            if not mitigated:
                fvgs.append(
                    {
                        "direction": "SELL",
                        "index": i,
                        "time": c2["time"],
                        "low": round(low_bound, 4),
                        "high": round(high_bound, 4),
                        "size": round(high_bound - low_bound, 4),
                    }
                )
    return fvgs


def find_fvg_touch(
    candles: list[dict[str, Any]],
    fvgs: list[dict[str, Any]],
    direction: str,
    tolerance: float = 0.0,
) -> dict[str, Any] | None:
    """Return the most recent unmitigated FVG tapped by the latest candle(s)."""
    if not candles or not fvgs:
        return None
    recent = candles[-2:]
    for fvg in reversed(fvgs):
        if fvg["direction"] != direction:
            continue
        # Ensure touch happens after FVG formation candle
        for c in recent:
            if c["time"] <= fvg["time"]:
                continue
            if c["low"] <= fvg["high"] + tolerance and c["high"] >= fvg["low"] - tolerance:
                return fvg
    return None


def detect_liquidity_sweep(
    candles: list[dict[str, Any]],
    lookback: int = 2,
    recent_bars: int = 5,
) -> dict[str, Any] | None:
    """
    Detect if any of the last `recent_bars` candles swept a prior Swing High/Low
    by wick and closed back inside the level.
    """
    n = len(candles)
    if n < lookback * 2 + 3:
        return None

    highs, lows = find_swings(candles[:-recent_bars], lookback=lookback)
    recent_slice = candles[-recent_bars:]

    # Bullish sweep: wick below prior swing low, close back above
    if lows:
        key_low = lows[-1]["price"]
        for c in reversed(recent_slice):
            if c["low"] < key_low and c["close"] > key_low:
                return {
                    "direction": "BUY",
                    "swept_level": round(key_low, 4),
                    "sweep_extreme": round(c["low"], 4),
                    "time": c["time"],
                }

    # Bearish sweep: wick above prior swing high, close back below
    if highs:
        key_high = highs[-1]["price"]
        for c in reversed(recent_slice):
            if c["high"] > key_high and c["close"] < key_high:
                return {
                    "direction": "SELL",
                    "swept_level": round(key_high, 4),
                    "sweep_extreme": round(c["high"], 4),
                    "time": c["time"],
                }
    return None


def detect_active_session(now_utc: datetime | None = None) -> dict[str, Any]:
    """Evaluate active London / New York trading sessions with NY 08:30 bonus window."""
    dt_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    ny_dt = dt_utc.astimezone(ZoneInfo("America/New_York"))
    ldn_dt = dt_utc.astimezone(ZoneInfo("Europe/London"))

    ny_mins = ny_dt.hour * 60 + ny_dt.minute
    ldn_mins = ldn_dt.hour * 60 + ldn_dt.minute

    is_ny_830 = (8 * 60 + 15) <= ny_mins <= (10 * 60)
    is_ny = (8 * 60) <= ny_mins <= (12 * 60 + 30)
    is_london = (8 * 60) <= ldn_mins <= (12 * 60)

    if is_ny_830:
        return {"name": "New York (08:30 Penceresi)", "active": True, "is_ny_830": True}
    if is_ny:
        return {"name": "New York", "active": True, "is_ny_830": False}
    if is_london:
        return {"name": "London", "active": True, "is_ny_830": False}
    return {"name": "Asia", "active": False, "is_ny_830": False}


def analyze_structure(
    candles_m5: list[dict[str, Any]],
    candles_m15: list[dict[str, Any]],
    candles_h1: list[dict[str, Any]],
    symbol: str = "XAUUSD",
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Run full SMC/ICT market structure analysis across H1, M15, and M5 candles."""
    trend_h1 = detect_trend(candles_h1, lookback=2)
    trend_m15 = detect_trend(candles_m15, lookback=2)
    atr_m5 = calculate_atr(candles_m5, period=14)
    atr_m15 = calculate_atr(candles_m15, period=14)

    fvgs_m5 = detect_unmitigated_fvgs(candles_m5)
    fvgs_m15 = detect_unmitigated_fvgs(candles_m15)

    sweep_m15 = detect_liquidity_sweep(candles_m15, lookback=2, recent_bars=5)
    sweep_m5 = detect_liquidity_sweep(candles_m5, lookback=2, recent_bars=5)

    m5_highs, m5_lows = find_swings(candles_m5, lookback=2)
    m15_highs, m15_lows = find_swings(candles_m15, lookback=2)

    session = detect_active_session(now_utc)
    current_price = candles_m5[-1]["close"] if candles_m5 else 0.0

    tol = max(0.05, atr_m5 * 0.15)
    touch_buy = find_fvg_touch(candles_m5, fvgs_m5, "BUY", tol) or find_fvg_touch(candles_m15, fvgs_m15, "BUY", tol)
    touch_sell = find_fvg_touch(candles_m5, fvgs_m5, "SELL", tol) or find_fvg_touch(candles_m15, fvgs_m15, "SELL", tol)

    return {
        "symbol": symbol,
        "timestamp": (now_utc or datetime.now(timezone.utc)).isoformat(),
        "price": round(current_price, 2),
        "trend_h1": trend_h1,
        "trend_m15": trend_m15,
        "atr_m5": atr_m5,
        "atr_m15": atr_m15,
        "fvg_m5_count": len(fvgs_m5),
        "fvg_m15_count": len(fvgs_m15),
        "fvg_touch": {"BUY": touch_buy, "SELL": touch_sell},
        "sweep_m15": sweep_m15,
        "sweep_m5": sweep_m5,
        "last_swing_high": (m15_highs[-1]["price"] if m15_highs else (m5_highs[-1]["price"] if m5_highs else None)),
        "last_swing_low": (m15_lows[-1]["price"] if m15_lows else (m5_lows[-1]["price"] if m5_lows else None)),
        "session": session,
    }
