from __future__ import annotations

from typing import Any

MIN_CANDLES = 5
MIN_PRIOR_BARS = 3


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


def _normalize_candles(raw_candles: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not raw_candles or not isinstance(raw_candles, list):
        return []
    out: list[dict[str, Any]] = []
    for c in raw_candles:
        if not isinstance(c, dict):
            continue
        o = _to_float(c.get("open"))
        h = _to_float(c.get("high"))
        l = _to_float(c.get("low"))
        cl = _to_float(c.get("close"))
        if o is None or h is None or l is None or cl is None:
            continue
        out.append(
            {
                "time": c.get("time"),
                "open": o,
                "high": h,
                "low": l,
                "close": cl,
            }
        )
    return out


def _empty_result(direction: str | None) -> dict[str, Any]:
    norm_dir = direction if direction in ("BUY", "SELL") else None
    return {
        "ob_found": False,
        "ob_timeframe": None,
        "ob_direction": norm_dir,
        "ob_time": None,
        "ob_proximal": None,
        "ob_distal": None,
        "ob_mean_threshold": None,
        "ob_impulse_ratio": None,
        "ob_mitigated": False,
        "ob_mitigated_at": None,
        "ob_mitigation_depth": None,
        "ob_invalidated": False,
        "ob_passed": False,
    }


def _scan_timeframe(
    candles: list[dict[str, Any]],
    direction: str,
    tf_label: str,
    entry_price: float | None,
    *,
    impulse_multiplier: float = 1.5,
    impulse_lookback: int = 10,
    recent_bars: int = 25,
    max_ob_gap: int = 3,
) -> dict[str, Any] | None:
    n = len(candles)
    if n < MIN_CANDLES:
        return None

    bodies = [abs(c["close"] - c["open"]) for c in candles]
    search_start = max(MIN_PRIOR_BARS + 1, n - max(1, recent_bars))
    first_invalidated: dict[str, Any] | None = None

    for i in range(n - 1, search_start - 1, -1):
        imp = candles[i]
        if direction == "BUY" and not (imp["close"] > imp["open"]):
            continue
        if direction == "SELL" and not (imp["close"] < imp["open"]):
            continue

        prior_start = max(0, i - max(MIN_PRIOR_BARS, impulse_lookback))
        prior_bodies = bodies[prior_start:i]
        if len(prior_bodies) < MIN_PRIOR_BARS:
            continue
        avg_body = sum(prior_bodies) / len(prior_bodies)
        if avg_body <= 0:
            continue

        ratio = bodies[i] / avg_body
        if ratio < impulse_multiplier:
            continue

        # Find the last opposite-direction candle immediately before the impulse
        ob_idx: int | None = None
        for j in range(i - 1, max(-1, i - 1 - max(1, max_ob_gap)), -1):
            c_ob = candles[j]
            if c_ob["high"] <= c_ob["low"]:
                continue
            if direction == "BUY" and c_ob["close"] < c_ob["open"]:
                ob_idx = j
                break
            if direction == "SELL" and c_ob["close"] > c_ob["open"]:
                ob_idx = j
                break

        if ob_idx is None:
            continue

        ob_c = candles[ob_idx]
        if direction == "BUY":
            ob_proximal = round(ob_c["high"], 4)
            ob_distal = round(ob_c["low"], 4)
        else:
            ob_proximal = round(ob_c["low"], 4)
            ob_distal = round(ob_c["high"], 4)

        ob_mean_threshold = round((ob_proximal + ob_distal) / 2.0, 4)

        invalidated = False
        mitigated = False
        mitigation_depth: str | None = None
        mitigated_at: Any = None

        for k in range(i + 1, n):
            post = candles[k]
            if direction == "BUY":
                if post["close"] < ob_distal:
                    invalidated = True
                if post["low"] <= ob_mean_threshold:
                    if not mitigated:
                        mitigated_at = post.get("time")
                    mitigated = True
                    mitigation_depth = "mean_threshold"
                elif post["low"] <= ob_proximal and not mitigated:
                    mitigated = True
                    mitigation_depth = "proximal"
                    mitigated_at = post.get("time")
            else:
                if post["close"] > ob_distal:
                    invalidated = True
                if post["high"] >= ob_mean_threshold:
                    if not mitigated:
                        mitigated_at = post.get("time")
                    mitigated = True
                    mitigation_depth = "mean_threshold"
                elif post["high"] >= ob_proximal and not mitigated:
                    mitigated = True
                    mitigation_depth = "proximal"
                    mitigated_at = post.get("time")

        if entry_price is not None and not invalidated:
            if direction == "BUY":
                if entry_price <= ob_mean_threshold:
                    mitigated = True
                    mitigation_depth = "mean_threshold"
                elif entry_price <= ob_proximal and not mitigated:
                    mitigated = True
                    mitigation_depth = "proximal"
            else:
                if entry_price >= ob_mean_threshold:
                    mitigated = True
                    mitigation_depth = "mean_threshold"
                elif entry_price >= ob_proximal and not mitigated:
                    mitigated = True
                    mitigation_depth = "proximal"

        result = {
            "ob_found": True,
            "ob_timeframe": tf_label,
            "ob_direction": direction,
            "ob_time": ob_c.get("time"),
            "ob_proximal": ob_proximal,
            "ob_distal": ob_distal,
            "ob_mean_threshold": ob_mean_threshold,
            "ob_impulse_ratio": round(ratio, 2),
            "ob_mitigated": mitigated,
            "ob_mitigated_at": mitigated_at,
            "ob_mitigation_depth": mitigation_depth,
            "ob_invalidated": invalidated,
            "ob_passed": bool(mitigated and not invalidated),
        }

        if not invalidated:
            return result
        if first_invalidated is None:
            first_invalidated = result

    return first_invalidated


def evaluate_order_block_mitigation(
    candidate: dict[str, Any] | None,
    candles_m5: list[dict[str, Any]] | None = None,
    candles_m15: list[dict[str, Any]] | None = None,
    *,
    impulse_multiplier: float = 1.5,
    impulse_lookback: int = 10,
    recent_bars: int = 25,
    max_ob_gap: int = 3,
) -> dict[str, Any]:
    """
    Read-only shadow scorer that detects the nearest valid SMC Order Block (OB)
    for a candidate signal across M5 (preferred) and M15 candles, computes its
    50% Mean Threshold, and checks whether price mitigated (retested) the zone.

    Never raises on missing/insufficient/malformed candle data.
    """
    if not isinstance(candidate, dict):
        return _empty_result(None)

    direction = str(candidate.get("direction") or "").strip().upper()
    if direction not in ("BUY", "SELL"):
        return _empty_result(direction or None)

    entry_price = _to_float(candidate.get("entry"))
    if entry_price is None:
        entry_price = _to_float(candidate.get("price"))

    m5 = _normalize_candles(candles_m5)
    m15 = _normalize_candles(candles_m15)

    for tf_label, series in (("M5", m5), ("M15", m15)):
        res = _scan_timeframe(
            series,
            direction,
            tf_label,
            entry_price,
            impulse_multiplier=impulse_multiplier,
            impulse_lookback=impulse_lookback,
            recent_bars=recent_bars,
            max_ob_gap=max_ob_gap,
        )
        if res is not None:
            return res

    return _empty_result(direction)
