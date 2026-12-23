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
        "H4": mt5.TIMEFRAME_H4,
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


def _compute_broker_offset_seconds(tick_time: int | float | None, now_epoch: float | None = None) -> int:
    """
    Estimate MT5 broker server UTC offset in seconds (rounded to nearest 30 minutes).
    For example, a UTC+3 broker tick at 20:24 when real UTC is 17:24 returns +10800.
    """
    if not tick_time:
        return 0
    now_ts = now_epoch if now_epoch is not None else datetime.now(timezone.utc).timestamp()
    raw_diff = float(tick_time) - float(now_ts)
    # Ignore wildly stale ticks (e.g., weekend closed market > 15h behind)
    if raw_diff < -15 * 3600 or raw_diff > 15 * 3600:
        return 0
    half_hour_steps = round(raw_diff / 1800.0)
    return int(half_hour_steps * 1800)


def _detect_mt5_broker_offset_seconds(symbol: str) -> int:
    if mt5 is None:
        return 0
    tick = mt5.symbol_info_tick(symbol)
    if tick is None or not getattr(tick, "time", None):
        return 0
    return _compute_broker_offset_seconds(int(tick.time))


def fetch_mt5_candles(
    symbol: str = "XAUUSD",
    timeframe_label: str = "M5",
    count: int = 120,
) -> list[dict[str, Any]] | None:
    """Fetch OHLC candles from local MT5 terminal as true UTC dicts."""
    if mt5 is None:
        return None
    from backend.mt5_sync import _initialize_mt5

    ok, _ = _initialize_mt5()
    if not ok:
        return None
    try:
        mt5.symbol_select(symbol, True)
        broker_offset = _detect_mt5_broker_offset_seconds(symbol)
        tf = _timeframe_constant(timeframe_label)
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, int(count))
        if rates is None or len(rates) == 0:
            return None
        out: list[dict[str, Any]] = []
        for r in rates:
            dt_utc = datetime.fromtimestamp(int(r["time"]) - broker_offset, tz=timezone.utc)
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
    """Fetch M5, M15, and H1 candles in a single MT5 session with true UTC timestamps."""
    if mt5 is None:
        return None
    from backend.mt5_sync import _initialize_mt5

    ok, _ = _initialize_mt5()
    if not ok:
        return None
    try:
        mt5.symbol_select(symbol, True)
        broker_offset = _detect_mt5_broker_offset_seconds(symbol)
        bundle: dict[str, list[dict[str, Any]]] = {}
        for label, cnt in (("M5", 350), ("M15", 160), ("H1", 120)):
            tf = _timeframe_constant(label)
            rates = mt5.copy_rates_from_pos(symbol, tf, 0, cnt)
            if rates is None or len(rates) == 0:
                return None
            bundle[label] = [
                {
                    "time": datetime.fromtimestamp(int(r["time"]) - broker_offset, tz=timezone.utc).isoformat(),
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
    recent_bars: int = 10,
    tf_label: str = "M15",
    direction: str | None = None,
) -> dict[str, Any] | None:
    """
    Detect if any of the last `recent_bars` candles swept a prior Swing High/Low
    by wick and closed back inside the level without a sustained close outside.
    """
    n = len(candles)
    if n < lookback * 2 + 3:
        return None

    search_start = max(0, n - recent_bars)
    candidates: list[dict[str, Any]] = []

    for dir_check in (("BUY", "SELL") if direction is None else (direction,)):
        for i in range(n - 1, search_start - 1, -1):
            prior_end = i
            if prior_end < lookback * 2 + 1:
                continue
            highs, lows = find_swings(candles[:prior_end], lookback=lookback)
            c = candles[i]
            subsequent = candles[i + 1 :]

            if dir_check == "BUY" and lows:
                key_low = float(lows[-1]["price"])
                if float(c["low"]) < key_low and float(c["close"]) > key_low:
                    # Ensure no sustained close below the swept level after the rejection wick
                    if all(float(sc["close"]) >= key_low for sc in subsequent):
                        candidates.append(
                            {
                                "direction": "BUY",
                                "level_name": f"{tf_label} Swing Low",
                                "sweep_type": f"{tf_label.upper()}_SWING_LOW",
                                "label": f"{tf_label} Likidite Alımı",
                                "swept_level": round(key_low, 4),
                                "sweep_level": round(key_low, 4),
                                "sweep_extreme": round(float(c["low"]), 4),
                                "time": c["time"],
                                "index": i,
                                "is_key_level": False,
                            }
                        )
                        break

            if dir_check == "SELL" and highs:
                key_high = float(highs[-1]["price"])
                if float(c["high"]) > key_high and float(c["close"]) < key_high:
                    # Ensure no sustained close above the swept level after the rejection wick
                    if all(float(sc["close"]) <= key_high for sc in subsequent):
                        candidates.append(
                            {
                                "direction": "SELL",
                                "level_name": f"{tf_label} Swing High",
                                "sweep_type": f"{tf_label.upper()}_SWING_HIGH",
                                "label": f"{tf_label} Likidite Alımı",
                                "swept_level": round(key_high, 4),
                                "sweep_level": round(key_high, 4),
                                "sweep_extreme": round(float(c["high"]), 4),
                                "time": c["time"],
                                "index": i,
                                "is_key_level": False,
                            }
                        )
                        break

    if not candidates:
        return None
    candidates.sort(key=lambda s: s["index"], reverse=True)
    return candidates[0]


def compute_pdh_pdl(candles: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Compute Previous Day High / Low (PDH / PDL) from the prior trading date in candles (UTC)."""
    if not candles:
        return None
    by_day: dict[str, list[dict[str, Any]]] = {}
    for c in candles:
        dt = datetime.fromisoformat(c["time"]).astimezone(timezone.utc)
        by_day.setdefault(dt.date().isoformat(), []).append(c)

    days = sorted(by_day.keys())
    if len(days) < 2:
        return None
    prev_day = days[-2]
    prev_candles = by_day[prev_day]
    return {
        "date": prev_day,
        "pdh": round(max(float(c["high"]) for c in prev_candles), 4),
        "pdl": round(min(float(c["low"]) for c in prev_candles), 4),
    }


def compute_asian_range(candles: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Compute Asian session High / Low (UTC 00:00–06:00) for the latest trading date in candles."""
    if not candles:
        return None
    latest_dt = datetime.fromisoformat(candles[-1]["time"]).astimezone(timezone.utc)
    target_date = latest_dt.date()
    asian = []
    for c in candles:
        dt = datetime.fromisoformat(c["time"]).astimezone(timezone.utc)
        if dt.date() == target_date and 0 <= dt.hour < 6:
            asian.append(c)
    if not asian:
        return None
    return {
        "date": target_date.isoformat(),
        "high": round(max(float(c["high"]) for c in asian), 4),
        "low": round(min(float(c["low"]) for c in asian), 4),
    }


def compute_london_range(candles: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Compute London session High / Low (UTC 08:00–12:00) for the latest trading date in candles."""
    if not candles:
        return None
    latest_dt = datetime.fromisoformat(candles[-1]["time"]).astimezone(timezone.utc)
    target_date = latest_dt.date()
    london = []
    for c in candles:
        dt = datetime.fromisoformat(c["time"]).astimezone(timezone.utc)
        if dt.date() == target_date and 8 <= dt.hour < 12:
            london.append(c)
    if not london:
        return None
    return {
        "date": target_date.isoformat(),
        "high": round(max(float(c["high"]) for c in london), 4),
        "low": round(min(float(c["low"]) for c in london), 4),
    }


def resample_candles(candles: list[dict[str, Any]], hours: int = 4) -> list[dict[str, Any]]:
    """Aggregate lower-timeframe UTC candles (e.g. H1) into larger UTC buckets (e.g. H4)."""
    if not candles or hours <= 1:
        return list(candles)
    buckets: dict[str, list[dict[str, Any]]] = {}
    for c in candles:
        dt = datetime.fromisoformat(c["time"]).astimezone(timezone.utc)
        bucket_hour = (dt.hour // hours) * hours
        bucket_dt = dt.replace(hour=bucket_hour, minute=0, second=0, microsecond=0)
        buckets.setdefault(bucket_dt.isoformat(), []).append(c)

    out: list[dict[str, Any]] = []
    for key in sorted(buckets.keys()):
        group = buckets[key]
        out.append(
            {
                "time": key,
                "open": float(group[0]["open"]),
                "high": max(float(g["high"]) for g in group),
                "low": min(float(g["low"]) for g in group),
                "close": float(group[-1]["close"]),
                "tick_volume": sum(int(g.get("tick_volume", 0)) for g in group),
            }
        )
    return out


def detect_key_level_sweep(
    candles: list[dict[str, Any]],
    pdh_pdl: dict[str, Any] | None = None,
    asian_range: dict[str, Any] | None = None,
    london_range: dict[str, Any] | None = None,
    recent_bars: int = 10,
    direction: str | None = None,
) -> dict[str, Any] | None:
    """
    Detect a wick-rejected liquidity sweep directly on PDH/PDL, Asian High/Low, or London High/Low.
    Ensures no subsequent candle made a sustained body close beyond the swept level.
    """
    if not candles or (not pdh_pdl and not asian_range and not london_range):
        return None
    n = len(candles)
    search_start = max(0, n - recent_bars)

    levels: list[tuple[str, str, str, str, float, int | None]] = []
    if pdh_pdl:
        levels.append(("BUY", "PDL", "PDL", "PDL Sweep", float(pdh_pdl["pdl"]), None))
        levels.append(("SELL", "PDH", "PDH", "PDH Sweep", float(pdh_pdl["pdh"]), None))
    if asian_range:
        levels.append(("BUY", "Asian Low", "ASIAN_LOW", "Asian Low Sweep", float(asian_range["low"]), 6))
        levels.append(("SELL", "Asian High", "ASIAN_HIGH", "Asian High Sweep", float(asian_range["high"]), 6))
    if london_range:
        levels.append(("BUY", "London Low", "LONDON_LOW", "London Low Sweep", float(london_range["low"]), 12))
        levels.append(("SELL", "London High", "LONDON_HIGH", "London High Sweep", float(london_range["high"]), 12))

    for dir_check, level_name, sweep_type, label, level_price, min_hour in levels:
        if direction is not None and dir_check != direction:
            continue
        for i in range(n - 1, search_start - 1, -1):
            c = candles[i]
            if min_hour is not None:
                c_dt = datetime.fromisoformat(c["time"]).astimezone(timezone.utc)
                if c_dt.hour < min_hour:
                    continue
            subsequent = candles[i + 1 :]
            if dir_check == "BUY":
                if float(c["low"]) < level_price and float(c["close"]) > level_price:
                    if all(float(sc["close"]) >= level_price for sc in subsequent):
                        return {
                            "direction": "BUY",
                            "level_name": level_name,
                            "sweep_type": sweep_type,
                            "label": label,
                            "swept_level": round(level_price, 4),
                            "sweep_level": round(level_price, 4),
                            "sweep_extreme": round(float(c["low"]), 4),
                            "time": c["time"],
                            "index": i,
                            "is_key_level": True,
                        }
            else:
                if float(c["high"]) > level_price and float(c["close"]) < level_price:
                    if all(float(sc["close"]) <= level_price for sc in subsequent):
                        return {
                            "direction": "SELL",
                            "level_name": level_name,
                            "sweep_type": sweep_type,
                            "label": label,
                            "swept_level": round(level_price, 4),
                            "sweep_level": round(level_price, 4),
                            "sweep_extreme": round(float(c["high"]), 4),
                            "time": c["time"],
                            "index": i,
                            "is_key_level": True,
                        }
    return None


def detect_displacement(
    candles: list[dict[str, Any]],
    lookback: int = 14,
    recent_bars: int = 3,
    multiplier: float = 1.5,
    direction: str | None = None,
) -> dict[str, Any]:
    """
    Detect strong breakout/displacement candle(s) in the last `recent_bars` (default 1–3):
    - Single candle with |close - open| >= `multiplier` * avg body of previous `lookback` candles, OR
    - Two consecutive same-direction candles each >= 1.1 * avg body (combined >= 2.2x avg body).
    """
    n = len(candles)
    if n < 5:
        return {"displacement": False, "direction": None, "ratio": 0.0, "time": None, "index": None, "mode": None}

    bodies = [abs(float(c["close"]) - float(c["open"])) for c in candles]
    dirs = ["BUY" if float(c["close"]) >= float(c["open"]) else "SELL" for c in candles]
    start_i = max(1, n - recent_bars)

    best_seen_ratio = 0.0
    # 1. Single-candle displacement check (most recent first)
    for i in range(n - 1, start_i - 1, -1):
        if direction is not None and dirs[i] != direction:
            continue
        base_slice = bodies[max(0, i - lookback) : i]
        avg_body = (sum(base_slice) / len(base_slice)) if base_slice else 0.0
        if avg_body <= 0:
            continue
        ratio = bodies[i] / avg_body
        if ratio > best_seen_ratio:
            best_seen_ratio = ratio
        if ratio >= multiplier:
            return {
                "displacement": True,
                "direction": dirs[i],
                "ratio": round(ratio, 2),
                "time": candles[i]["time"],
                "index": i,
                "mode": "single",
            }

    # 2. Consecutive 2-candle impulse check
    for i in range(n - 1, start_i - 1, -1):
        if i < 1:
            continue
        if dirs[i] != dirs[i - 1]:
            continue
        if direction is not None and dirs[i] != direction:
            continue
        base_slice = bodies[max(0, i - 1 - lookback) : i - 1]
        if not base_slice:
            base_slice = bodies[: max(1, i - 1)]
        avg_body = (sum(base_slice) / len(base_slice)) if base_slice else 0.0
        if avg_body <= 0:
            continue
        r1 = bodies[i - 1] / avg_body
        r2 = bodies[i] / avg_body
        if r1 >= 1.1 and r2 >= 1.1:
            combined_ratio = (bodies[i - 1] + bodies[i]) / avg_body
            return {
                "displacement": True,
                "direction": dirs[i],
                "ratio": round(combined_ratio, 2),
                "time": candles[i]["time"],
                "index": i,
                "mode": "consecutive",
            }

    return {
        "displacement": False,
        "direction": direction,
        "ratio": round(best_seen_ratio, 2),
        "time": None,
        "index": None,
        "mode": None,
    }


def _check_mss_on_tf(
    candles: list[dict[str, Any]],
    direction: str,
    tf_label: str,
    sweep_time: str | None = None,
    recent_bars: int = 3,
    lookback: int = 2,
) -> dict[str, Any]:
    """Check if a body close in the last `recent_bars` broke the nearest prior swing high/low and held."""
    n = len(candles)
    if n < lookback * 2 + 2:
        return {"mss_confirmed": False, "level": None, "timeframe": None, "time": None}

    last_close = float(candles[-1]["close"])
    breakout_start = max(1, n - recent_bars)
    for i in range(n - 1, breakout_start - 1, -1):
        c = candles[i]
        if sweep_time and c["time"] < sweep_time:
            continue
        prior = candles[:i]
        if len(prior) < lookback * 2 + 1:
            continue
        highs, lows = find_swings(prior, lookback=lookback)
        prev_close = float(candles[i - 1]["close"])
        c_open = float(c["open"])
        c_close = float(c["close"])
        if direction == "BUY":
            if not highs:
                continue
            target = float(highs[-1]["price"])
            if c_close > target and c_close > c_open and prev_close <= target and last_close >= target:
                return {
                    "mss_confirmed": True,
                    "level": round(target, 4),
                    "timeframe": tf_label,
                    "time": c["time"],
                }
        else:
            if not lows:
                continue
            target = float(lows[-1]["price"])
            if c_close < target and c_close < c_open and prev_close >= target and last_close <= target:
                return {
                    "mss_confirmed": True,
                    "level": round(target, 4),
                    "timeframe": tf_label,
                    "time": c["time"],
                }

    return {"mss_confirmed": False, "level": None, "timeframe": None, "time": None}


def detect_mss(
    candles_m5: list[dict[str, Any]],
    candles_m15: list[dict[str, Any]],
    direction: str,
    sweep_time: str | None = None,
    recent_bars: int = 3,
    lookback: int = 2,
) -> dict[str, Any]:
    """Confirm Market Structure Shift (MSS / CHoCH) on M5 or M15 via body close beyond nearest swing."""
    m5_res = _check_mss_on_tf(candles_m5, direction, "M5", sweep_time=sweep_time, recent_bars=recent_bars, lookback=lookback)
    if m5_res["mss_confirmed"]:
        return m5_res
    return _check_mss_on_tf(candles_m15, direction, "M15", sweep_time=sweep_time, recent_bars=recent_bars, lookback=lookback)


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
    candles_h4: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run full 3-stage SMC/ICT market structure analysis across H4, H1, M15, and M5 candles."""
    trend_h1 = detect_trend(candles_h1, lookback=2)
    h4_source = candles_h4 if candles_h4 else resample_candles(candles_h1, hours=4)
    trend_h4 = detect_trend(h4_source, lookback=2) if len(h4_source) >= 5 else "RANGE"
    trend_m15 = detect_trend(candles_m15, lookback=2)
    atr_m5 = calculate_atr(candles_m5, period=14)
    atr_m15 = calculate_atr(candles_m15, period=14)

    fvgs_m5 = detect_unmitigated_fvgs(candles_m5)
    fvgs_m15 = detect_unmitigated_fvgs(candles_m15)

    pdh_pdl = compute_pdh_pdl(candles_h1) or compute_pdh_pdl(candles_m15)
    asian_range = compute_asian_range(candles_m15) or compute_asian_range(candles_m5)
    london_range = compute_london_range(candles_m15) or compute_london_range(candles_m5)

    sweep_m15 = detect_liquidity_sweep(candles_m15, lookback=2, recent_bars=6, tf_label="M15")
    sweep_m5 = detect_liquidity_sweep(candles_m5, lookback=2, recent_bars=10, tf_label="M5")
    key_sweep = (
        detect_key_level_sweep(candles_m5, pdh_pdl=pdh_pdl, asian_range=asian_range, london_range=london_range, recent_bars=10)
        or detect_key_level_sweep(candles_m15, pdh_pdl=pdh_pdl, asian_range=asian_range, london_range=london_range, recent_bars=6)
    )

    # Direction-specific sweeps (preferring key level > M15 swing > M5 swing)
    sweeps_by_dir: dict[str, dict[str, Any] | None] = {}
    for d in ("BUY", "SELL"):
        ks_d = (
            detect_key_level_sweep(candles_m5, pdh_pdl=pdh_pdl, asian_range=asian_range, london_range=london_range, recent_bars=10, direction=d)
            or detect_key_level_sweep(candles_m15, pdh_pdl=pdh_pdl, asian_range=asian_range, london_range=london_range, recent_bars=6, direction=d)
        )
        sw15_d = detect_liquidity_sweep(candles_m15, lookback=2, recent_bars=6, tf_label="M15", direction=d)
        sw5_d = detect_liquidity_sweep(candles_m5, lookback=2, recent_bars=10, tf_label="M5", direction=d)
        sweeps_by_dir[d] = ks_d or sw15_d or sw5_d

    # Direction-specific Displacement (1–3 bars, >=1.5x avg of prev 10–14 bars)
    disp_buy = detect_displacement(candles_m5, lookback=14, recent_bars=3, multiplier=1.5, direction="BUY")
    disp_sell = detect_displacement(candles_m5, lookback=14, recent_bars=3, multiplier=1.5, direction="SELL")
    displacement_by_dir = {"BUY": disp_buy, "SELL": disp_sell}
    displacement_info = disp_buy if disp_buy["displacement"] else (disp_sell if disp_sell["displacement"] else detect_displacement(candles_m5, lookback=14, recent_bars=3, multiplier=1.5))

    # Direction-specific MSS / CHoCH confirmation (body close past nearest M5/M15 swing)
    mss_by_dir = {
        "BUY": detect_mss(candles_m5, candles_m15, "BUY", sweep_time=(sweeps_by_dir["BUY"] or {}).get("time"), recent_bars=3, lookback=2),
        "SELL": detect_mss(candles_m5, candles_m15, "SELL", sweep_time=(sweeps_by_dir["SELL"] or {}).get("time"), recent_bars=3, lookback=2),
    }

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
        "trend_h4": trend_h4,
        "trend_h1": trend_h1,
        "trend_m15": trend_m15,
        "atr_m5": atr_m5,
        "atr_m15": atr_m15,
        "fvg_m5_count": len(fvgs_m5),
        "fvg_m15_count": len(fvgs_m15),
        "fvg_touch": {"BUY": touch_buy, "SELL": touch_sell},
        "sweep_m15": sweep_m15,
        "sweep_m5": sweep_m5,
        "pdh_pdl": pdh_pdl,
        "asian_range": asian_range,
        "london_range": london_range,
        "key_sweep": key_sweep,
        "sweeps_by_dir": sweeps_by_dir,
        "displacement": displacement_info["displacement"],
        "displacement_info": displacement_info,
        "displacement_by_dir": displacement_by_dir,
        "mss_by_dir": mss_by_dir,
        "last_swing_high": (m15_highs[-1]["price"] if m15_highs else (m5_highs[-1]["price"] if m5_highs else None)),
        "last_swing_low": (m15_lows[-1]["price"] if m15_lows else (m5_lows[-1]["price"] if m5_lows else None)),
        "session": session,
    }
