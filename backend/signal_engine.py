from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

DEFAULT_WEIGHTS = {
    "trend": 20,
    "h1_bonus": 10,
    "h1_counter_penalty": -15,
    "sweep": 25,
    "key_sweep_bonus": 10,
    "fvg": 30,
    "session": 15,
    "atr": 10,
}


def compute_lot_size(
    entry: float,
    sl: float,
    risk_usd: float,
    symbol: str = "XAUUSD",
) -> float:
    """
    Calculate lot size rounded down to 0.01 step for a given USD risk.
    For XAUUSD, 1.00 lot = 100 oz ($1.00 move = $100 PnL).
    """
    distance = abs(float(entry) - float(sl))
    if distance <= 0 or risk_usd <= 0:
        return 0.01
    contract_value = 100.0 if "XAU" in symbol.upper() else 100000.0
    raw_lot = risk_usd / (distance * contract_value)
    floored = math.floor(raw_lot * 100.0) / 100.0
    return max(0.01, round(floored, 2))


def _score_direction(
    direction: str,
    analysis: dict[str, Any],
    weights: dict[str, int],
) -> tuple[int, list[str], dict[str, Any]]:
    score = 0
    triggers: list[str] = []
    details: dict[str, Any] = {}

    # 1. Trend alignment (+20) + MTF H1 trend filter (+10 aligned / -15 counter-trend)
    expected_trend = "BULLISH" if direction == "BUY" else "BEARISH"
    opposite_trend = "BEARISH" if direction == "BUY" else "BULLISH"
    trend_h1 = analysis.get("trend_h1")
    trend_m15 = analysis.get("trend_m15")
    if trend_h1 == expected_trend or trend_m15 == expected_trend:
        score += weights["trend"]
        tf_lbl = "H1" if trend_h1 == expected_trend else "M15"
        triggers.append("trend")
        details["trend_label"] = f"{tf_lbl} {expected_trend}"
    if trend_h1 == expected_trend:
        score += weights["h1_bonus"]
    elif trend_h1 == opposite_trend:
        score += weights["h1_counter_penalty"]
        details["counter_trend_h1"] = True

    # 2. Liquidity sweep (+25) + PDH/PDL/Asian key level bonus (+10)
    key_sweep = analysis.get("key_sweep")
    sweep_m15 = analysis.get("sweep_m15")
    sweep_m5 = analysis.get("sweep_m5")
    if key_sweep and key_sweep.get("direction") == direction:
        score += weights["sweep"] + weights["key_sweep_bonus"]
        triggers.append("sweep")
        details["sweep_label"] = key_sweep.get("label") or f"{key_sweep.get('level_name', 'Key')} Sweep"
        details["sweep_extreme"] = key_sweep["sweep_extreme"]
    else:
        matched_sweep = None
        sweep_tf = ""
        if sweep_m15 and sweep_m15.get("direction") == direction:
            matched_sweep = sweep_m15
            sweep_tf = "M15"
        elif sweep_m5 and sweep_m5.get("direction") == direction:
            matched_sweep = sweep_m5
            sweep_tf = "M5"
        if matched_sweep:
            score += weights["sweep"]
            triggers.append("sweep")
            details["sweep_label"] = f"{sweep_tf} Likidite Alımı"
            details["sweep_extreme"] = matched_sweep["sweep_extreme"]

    # 3. Unmitigated FVG touch (+30)
    fvg = (analysis.get("fvg_touch") or {}).get(direction)
    if fvg:
        score += weights["fvg"]
        triggers.append("fvg")
        fvg_type = "Bullish FVG" if direction == "BUY" else "Bearish FVG"
        details["fvg_label"] = f"M5 {fvg_type}"
        details["fvg_zone"] = fvg

    # 4. Active London / New York session (+15)
    session = analysis.get("session") or {}
    if session.get("active"):
        score += weights["session"]
        triggers.append("session")
        details["session_label"] = session.get("name", "London/NY")

    # 5. ATR volatility suitability (+10)
    atr_m5 = float(analysis.get("atr_m5") or 0.0)
    price = float(analysis.get("price") or 0.0)
    if atr_m5 > 0 and price > 0:
        # Gold M5 healthy ATR typically between $0.40 and $18.00
        if "XAU" in str(analysis.get("symbol", "")).upper():
            healthy = 0.4 <= atr_m5 <= 18.0
        else:
            ratio = atr_m5 / price
            healthy = 0.0002 <= ratio <= 0.01
        if healthy:
            score += weights["atr"]
            triggers.append("atr")

    # 6. Displacement check (metadata flag + trigger label)
    disp_info = analysis.get("displacement_info") or {}
    has_disp = bool(analysis.get("displacement"))
    if has_disp and (disp_info.get("direction") in (None, direction)):
        details["displacement"] = True
    else:
        details["displacement"] = False

    return max(0, min(100, score)), triggers, details


def is_on_cooldown(
    candidate: dict[str, Any],
    recent_signals: list[dict[str, Any]],
    cooldown_min: int = 45,
    price_band: float = 5.0,
    now_utc: datetime | None = None,
) -> bool:
    """Prevent duplicate signals in the same direction and price zone within cooldown window."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = now - timedelta(minutes=max(1, cooldown_min))
    for s in recent_signals:
        if s.get("symbol") != candidate["symbol"]:
            continue
        if s.get("direction") != candidate["direction"]:
            continue
        created_raw = s.get("created_at")
        if not created_raw:
            continue
        try:
            created_dt = datetime.fromisoformat(created_raw).astimezone(timezone.utc)
        except ValueError:
            continue
        if created_dt >= cutoff:
            if abs(float(s.get("entry", 0.0)) - float(candidate["entry"])) <= price_band:
                return True
    return False


def has_pending_same_direction(
    candidate: dict[str, Any],
    recent_signals: list[dict[str, Any]],
) -> bool:
    """Block a new signal if a PENDING signal already exists for the same symbol and direction."""
    cand_sym = str(candidate.get("symbol", "")).upper().replace("/", "")
    cand_dir = candidate.get("direction")
    for s in recent_signals:
        if s.get("status") != "PENDING":
            continue
        if s.get("direction") != cand_dir:
            continue
        sig_sym = str(s.get("symbol", "")).upper().replace("/", "")
        if sig_sym == cand_sym or cand_sym in sig_sym or sig_sym in cand_sym:
            return True
    return False


def build_signal_candidate(
    analysis: dict[str, Any],
    settings: dict[str, Any],
    recent_signals: list[dict[str, Any]] | None = None,
    weights: dict[str, int] | None = None,
    now_utc: datetime | None = None,
    news_status: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """
    Score BUY and SELL setups from SMC/ICT analysis, filter by `signal_min_score`,
    skip during High-Impact USD news blackout (±30 min),
    compute structural SL + ATR buffer, 1:2 R:R TP, BEM-safe lot size, and anti-spam cooldown.
    """
    if news_status and news_status.get("news_blackout"):
        return None

    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    min_score = int(settings.get("signal_min_score", 80))
    rr_ratio = float(settings.get("signal_rr_ratio", 2.0))
    cooldown_min = int(settings.get("signal_cooldown_min", 45))

    starting_balance = float(settings.get("starting_balance", 100000.0))
    risk_pct = float(settings.get("signal_risk_pct", 0.5))
    max_risk_limit = abs(float(settings.get("single_trade_risk_limit", 1200.0)))
    risk_usd = round(min(starting_balance * (risk_pct / 100.0), max_risk_limit), 2)

    buy_score, buy_trigs, buy_det = _score_direction("BUY", analysis, w)
    sell_score, sell_trigs, sell_det = _score_direction("SELL", analysis, w)

    if buy_score >= sell_score:
        direction, score, triggers, det = "BUY", buy_score, buy_trigs, buy_det
    else:
        direction, score, triggers, det = "SELL", sell_score, sell_trigs, sell_det

    if score < min_score:
        return None

    symbol = analysis.get("symbol", "XAUUSD")
    entry = float(analysis.get("price") or 0.0)
    atr = max(float(analysis.get("atr_m5") or 1.5), 0.5)
    buffer = round(atr * 0.25, 2)

    if direction == "BUY":
        anchor = (
            det.get("sweep_extreme")
            or (det.get("fvg_zone", {}) or {}).get("low")
            or analysis.get("last_swing_low")
            or (entry - atr * 1.5)
        )
        sl = round(min(float(anchor) - buffer, entry - max(atr * 0.8, 1.5)), 2)
        risk_dist = round(entry - sl, 2)
        tp = round(entry + risk_dist * rr_ratio, 2)
    else:
        anchor = (
            det.get("sweep_extreme")
            or (det.get("fvg_zone", {}) or {}).get("high")
            or analysis.get("last_swing_high")
            or (entry + atr * 1.5)
        )
        sl = round(max(float(anchor) + buffer, entry + max(atr * 0.8, 1.5)), 2)
        risk_dist = round(sl - entry, 2)
        tp = round(entry - risk_dist * rr_ratio, 2)

    if risk_dist <= 0:
        return None

    lot = compute_lot_size(entry, sl, risk_usd, symbol=symbol)
    disp_flag = bool(det.get("displacement"))
    label_parts = [
        p
        for p in (
            det.get("sweep_label"),
            det.get("fvg_label"),
            "Displacement" if disp_flag else None,
            det.get("trend_label"),
        )
        if p
    ]
    trigger_label = " + ".join(label_parts) if label_parts else ", ".join(triggers)

    candidate = {
        "created_at": (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(),
        "symbol": symbol,
        "direction": direction,
        "entry": round(entry, 2),
        "sl": sl,
        "tp": tp,
        "risk_dist": risk_dist,
        "risk_usd": risk_usd,
        "rr_ratio": rr_ratio,
        "lot": lot,
        "score": score,
        "displacement": disp_flag,
        "triggers": triggers,
        "trigger_label": trigger_label,
        "session": (analysis.get("session") or {}).get("name", "Asia"),
        "news_note": (news_status or {}).get("same_day_note"),
    }

    if recent_signals and has_pending_same_direction(candidate, recent_signals):
        return None

    price_band = max(3.0, atr * 1.5) if "XAU" in symbol.upper() else max(0.001, atr * 1.5)
    if recent_signals and is_on_cooldown(candidate, recent_signals, cooldown_min=cooldown_min, price_band=price_band, now_utc=now_utc):
        return None

    return candidate
