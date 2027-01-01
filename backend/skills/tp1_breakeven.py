from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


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


def _parse_dt(raw: Any) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_prices(signal: dict[str, Any] | None) -> tuple[str | None, float | None, float | None, float | None]:
    if not isinstance(signal, dict):
        return None, None, None, None
    direction = str(signal.get("direction") or "").strip().upper()
    if direction not in ("BUY", "SELL"):
        return None, None, None, None

    entry = _to_float(signal.get("entry"))
    if entry is None:
        entry = _to_float(signal.get("entry_price"))
    sl = _to_float(signal.get("sl"))
    if sl is None:
        sl = _to_float(signal.get("sl_price"))
    tp = _to_float(signal.get("tp"))
    if tp is None:
        tp = _to_float(signal.get("tp_price"))
    return direction, entry, sl, tp


def evaluate_tp1_breakeven_plan(
    signal: dict[str, Any] | None,
    *,
    tp1_rr: float = 1.0,
    partial_close_pct: float = 0.5,
) -> dict[str, Any]:
    """
    Compute the read-only shadow exit plan for TP1 partial close + Breakeven move.
    Never modifies the signal or raises on incomplete input.
    """
    direction, entry, sl, tp = _extract_prices(signal)
    if direction is None or entry is None or sl is None:
        return {
            "tp1_price": None,
            "tp1_rr": float(tp1_rr),
            "partial_close_pct": float(partial_close_pct),
            "be_sl_price": None,
            "tp2_price": round(tp, 4) if tp is not None else None,
        }

    risk = abs(entry - sl)
    if risk <= 0:
        return {
            "tp1_price": None,
            "tp1_rr": float(tp1_rr),
            "partial_close_pct": float(partial_close_pct),
            "be_sl_price": round(entry, 4),
            "tp2_price": round(tp, 4) if tp is not None else None,
        }

    tp1_price = (entry + risk * tp1_rr) if direction == "BUY" else (entry - risk * tp1_rr)
    return {
        "tp1_price": round(tp1_price, 4),
        "tp1_rr": float(tp1_rr),
        "partial_close_pct": float(partial_close_pct),
        "be_sl_price": round(entry, 4),
        "tp2_price": round(tp, 4) if tp is not None else None,
    }


def _insufficient_result(classic_r: float = 0.0) -> dict[str, Any]:
    return {
        "outcome_tag": "INSUFFICIENT_DATA",
        "tp1_hit": False,
        "tp1_hit_at": None,
        "be_triggered": False,
        "shadow_r": 0.0,
        "classic_r": round(classic_r, 4),
        "delta_r": 0.0,
    }


def _normalize_candles(candles: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not candles or not isinstance(candles, list):
        return []
    out: list[dict[str, Any]] = []
    for c in candles:
        if not isinstance(c, dict):
            continue
        h = _to_float(c.get("high"))
        l = _to_float(c.get("low"))
        cl = _to_float(c.get("close"))
        if h is None or l is None or cl is None:
            continue
        out.append({"time": c.get("time"), "dt": _parse_dt(c.get("time")), "high": h, "low": l, "close": cl})
    return out


def simulate_tp1_breakeven_outcome(
    signal: dict[str, Any] | None,
    candles: list[dict[str, Any]] | None,
    *,
    tp1_rr: float = 1.0,
    partial_close_pct: float = 0.5,
) -> dict[str, Any]:
    """
    Simulate TP1 partial close + Breakeven stop management against post-entry candles.
    Conservative same-candle conflict rule:
    - Before TP1: SL wins over TP1 -> SL_BEFORE_TP1 (-1.0R).
    - After TP1: BE stop wins over TP2 -> TP1_THEN_BE (+0.5R at default 50%/1R).
    Never raises on missing/insufficient/malformed data.
    """
    direction, entry, sl, tp = _extract_prices(signal)
    explicit_classic_r = _to_float(signal.get("pnl_r")) if isinstance(signal, dict) else None
    if direction is None or entry is None or sl is None or tp is None:
        return _insufficient_result(0.0)

    risk = abs(entry - sl)
    if risk <= 0:
        return _insufficient_result(0.0)

    raw_list = _normalize_candles(candles)
    if not raw_list:
        return _insufficient_result(explicit_classic_r if explicit_classic_r is not None else 0.0)

    created_dt = _parse_dt(signal.get("created_at")) if isinstance(signal, dict) else None
    if created_dt is not None:
        eval_candles = [c for c in raw_list if c["dt"] is None or c["dt"] > created_dt]
    else:
        eval_candles = raw_list

    if not eval_candles:
        return _insufficient_result(explicit_classic_r if explicit_classic_r is not None else 0.0)

    tp2_rr = round(abs(tp - entry) / risk, 4)
    tp1_price = (entry + risk * tp1_rr) if direction == "BUY" else (entry - risk * tp1_rr)
    rem_pct = max(0.0, 1.0 - partial_close_pct)

    # Track classic 1:2 outcome in parallel if pnl_r wasn't explicitly supplied
    classic_outcome_r: float | None = explicit_classic_r
    if classic_outcome_r is None:
        for c in eval_candles:
            hit_sl = (c["low"] <= sl) if direction == "BUY" else (c["high"] >= sl)
            hit_tp2 = (c["high"] >= tp) if direction == "BUY" else (c["low"] <= tp)
            if hit_sl:
                classic_outcome_r = -1.0
                break
            if hit_tp2:
                classic_outcome_r = tp2_rr
                break
        if classic_outcome_r is None:
            classic_outcome_r = 0.0

    tp1_hit = False
    tp1_hit_at: str | None = None
    be_triggered = False

    for c in eval_candles:
        high = c["high"]
        low = c["low"]

        if not tp1_hit:
            hit_sl = (low <= sl) if direction == "BUY" else (high >= sl)
            hit_tp1 = (high >= tp1_price) if direction == "BUY" else (low <= tp1_price)
            if hit_sl:
                shadow_r = -1.0
                return {
                    "outcome_tag": "SL_BEFORE_TP1",
                    "tp1_hit": False,
                    "tp1_hit_at": None,
                    "be_triggered": False,
                    "shadow_r": round(shadow_r, 4),
                    "classic_r": round(classic_outcome_r, 4),
                    "delta_r": round(shadow_r - classic_outcome_r, 4),
                }
            if hit_tp1:
                tp1_hit = True
                tp1_hit_at = c["time"]
                be_triggered = True
                # Move SL to BE at TP1 hit; evaluate BE vs TP2 starting on the next candle
                continue
        else:
            hit_be = (low <= entry) if direction == "BUY" else (high >= entry)
            hit_tp2 = (high >= tp) if direction == "BUY" else (low <= tp)
            if hit_be:
                shadow_r = round(partial_close_pct * tp1_rr, 4)
                return {
                    "outcome_tag": "TP1_THEN_BE",
                    "tp1_hit": True,
                    "tp1_hit_at": tp1_hit_at,
                    "be_triggered": True,
                    "shadow_r": shadow_r,
                    "classic_r": round(classic_outcome_r, 4),
                    "delta_r": round(shadow_r - classic_outcome_r, 4),
                }
            if hit_tp2:
                shadow_r = round(partial_close_pct * tp1_rr + rem_pct * tp2_rr, 4)
                return {
                    "outcome_tag": "TP1_THEN_TP2",
                    "tp1_hit": True,
                    "tp1_hit_at": tp1_hit_at,
                    "be_triggered": True,
                    "shadow_r": shadow_r,
                    "classic_r": round(classic_outcome_r, 4),
                    "delta_r": round(shadow_r - classic_outcome_r, 4),
                }

    last_close = eval_candles[-1]["close"]
    raw_rem_r = ((last_close - entry) / risk) if direction == "BUY" else ((entry - last_close) / risk)
    if tp1_hit:
        shadow_r = round(partial_close_pct * tp1_rr + rem_pct * raw_rem_r, 4)
        outcome_tag = "TP1_THEN_EXPIRED"
    else:
        shadow_r = round(raw_rem_r, 4)
        outcome_tag = "EXPIRED_NO_TP1"

    return {
        "outcome_tag": outcome_tag,
        "tp1_hit": tp1_hit,
        "tp1_hit_at": tp1_hit_at,
        "be_triggered": be_triggered,
        "shadow_r": shadow_r,
        "classic_r": round(classic_outcome_r, 4),
        "delta_r": round(shadow_r - classic_outcome_r, 4),
    }
