from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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

MAX_DISPLACEMENT_RATIO = 2.5
ASIA_BLOCK_START_HOUR = 2
ASIA_BLOCK_END_HOUR = 10


def _istanbul_tz() -> Any:
    """Return Europe/Istanbul tzinfo, falling back to fixed UTC+3 when tzdata is absent."""
    try:
        return ZoneInfo("Europe/Istanbul")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=3))


def is_blocked_asia_session(now_utc: datetime | None = None) -> bool:
    """Return True when Istanbul local time is inside 02:00 <= hour < 10:00."""
    dt_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    ist_dt = dt_utc.astimezone(_istanbul_tz())
    return ASIA_BLOCK_START_HOUR <= ist_dt.hour < ASIA_BLOCK_END_HOUR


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


def _extract_sweep_for_direction(direction: str, analysis: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """Return (sweep_dict, is_key_level) for the given direction."""
    sweeps_by_dir = analysis.get("sweeps_by_dir")
    if isinstance(sweeps_by_dir, dict):
        sw = sweeps_by_dir.get(direction)
        if sw and sw.get("direction") in (None, direction):
            return sw, bool(sw.get("is_key_level"))

    key_sweep = analysis.get("key_sweep")
    if key_sweep and key_sweep.get("direction") == direction:
        return key_sweep, True

    sweep_m15 = analysis.get("sweep_m15")
    if sweep_m15 and sweep_m15.get("direction") == direction:
        return sweep_m15, bool(sweep_m15.get("is_key_level"))

    sweep_m5 = analysis.get("sweep_m5")
    if sweep_m5 and sweep_m5.get("direction") == direction:
        return sweep_m5, bool(sweep_m5.get("is_key_level"))

    return None, False


def _extract_displacement_for_direction(direction: str, analysis: dict[str, Any]) -> tuple[bool, float]:
    """Return (displacement_confirmed, displacement_ratio) for the given direction."""
    disp_by_dir = analysis.get("displacement_by_dir")
    if isinstance(disp_by_dir, dict) and direction in disp_by_dir:
        info = disp_by_dir.get(direction) or {}
        return bool(info.get("displacement")), round(float(info.get("ratio") or 0.0), 2)

    disp_info = analysis.get("displacement_info") or {}
    if bool(analysis.get("displacement")) and disp_info.get("direction") in (None, direction):
        return True, round(float(disp_info.get("ratio") or 0.0), 2)
    return False, round(float(disp_info.get("ratio") or 0.0), 2)


def _extract_mss_for_direction(direction: str, analysis: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Return (mss_confirmed, mss_info) for the given direction."""
    mss_by_dir = analysis.get("mss_by_dir")
    if isinstance(mss_by_dir, dict) and direction in mss_by_dir:
        info = mss_by_dir.get(direction) or {}
        return bool(info.get("mss_confirmed")), info
    return False, {}


def _infer_sweep_type(sweep: dict[str, Any], direction: str, is_key_level: bool, analysis: dict[str, Any]) -> str:
    if sweep.get("sweep_type"):
        return str(sweep["sweep_type"])
    level_name = str(sweep.get("level_name") or "").strip().upper()
    if level_name:
        return level_name.replace(" ", "_")
    side = "LOW" if direction == "BUY" else "HIGH"
    if sweep is analysis.get("sweep_m15"):
        return f"M15_SWING_{side}"
    if sweep is analysis.get("sweep_m5"):
        return f"M5_SWING_{side}"
    return f"KEY_SWING_{side}" if is_key_level else f"SWING_{side}"


def _format_level(val: float) -> str:
    rounded_1 = round(val, 1)
    rounded_2 = round(val, 2)
    return f"{rounded_1:.1f}" if rounded_1 == rounded_2 else f"{rounded_2:.2f}"


def format_structure_line(signal: dict[str, Any]) -> str | None:
    """Format concise single-line Telegram structural confirmation summary."""
    sweep_level = signal.get("sweep_level")
    disp_ratio = signal.get("displacement_ratio")
    mss_confirmed = signal.get("mss_confirmed")
    if sweep_level is None and disp_ratio is None and mss_confirmed is None:
        return None

    parts: list[str] = []
    if sweep_level is not None:
        parts.append(f"Sweep {_format_level(float(sweep_level))}")
    elif signal.get("sweep_type"):
        parts.append(f"Sweep {signal['sweep_type']}")
    if disp_ratio is not None:
        parts.append(f"Disp {float(disp_ratio):.1f}x")
    if mss_confirmed is not None:
        parts.append("MSS✓" if mss_confirmed else "MSS✗")
    return f"📐 Yapı: {' + '.join(parts)}" if parts else None


def format_news_context_line(signal: dict[str, Any]) -> str | None:
    """Format concise single-line Telegram news context under the structure line."""
    ctx = str(signal.get("news_context") or "").strip()
    if not ctx:
        return None
    if "önce" in ctx.lower():
        return f"📰 Haber: {ctx}"
    return f"📰 Yaklaşan: {ctx}"


def _score_direction(
    direction: str,
    analysis: dict[str, Any],
    weights: dict[str, int],
) -> tuple[int, list[str], dict[str, Any]]:
    score = 0
    triggers: list[str] = []
    details: dict[str, Any] = {}

    # 1. Trend alignment (+20) + MTF H1/H4 trend filter (+10 aligned / -15 counter-trend)
    expected_trend = "BULLISH" if direction == "BUY" else "BEARISH"
    opposite_trend = "BEARISH" if direction == "BUY" else "BULLISH"
    trend_h4 = analysis.get("trend_h4")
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
    details["counter_trend_htf"] = (trend_h1 == opposite_trend) or (trend_h4 == opposite_trend)

    # 2. Liquidity sweep (+25) + PDH/PDL/Asian/London key level bonus (+10)
    matched_sweep, is_key_level = _extract_sweep_for_direction(direction, analysis)
    details["has_sweep"] = matched_sweep is not None
    if matched_sweep:
        sweep_lvl = (
            matched_sweep.get("sweep_level")
            if matched_sweep.get("sweep_level") is not None
            else matched_sweep.get("swept_level")
        )
        sweep_type = _infer_sweep_type(matched_sweep, direction, is_key_level, analysis)
        details["sweep_level"] = round(float(sweep_lvl), 4) if sweep_lvl is not None else None
        details["sweep_type"] = sweep_type
        details["sweep_extreme"] = matched_sweep.get("sweep_extreme")
        triggers.append("sweep")
        if is_key_level:
            score += weights["sweep"] + weights["key_sweep_bonus"]
            details["sweep_label"] = matched_sweep.get("label") or f"{matched_sweep.get('level_name', 'Key')} Sweep"
        else:
            score += weights["sweep"]
            sweep_tf = "M15" if sweep_type.startswith("M15") else ("M5" if sweep_type.startswith("M5") else "HTF")
            details["sweep_label"] = matched_sweep.get("label") or f"{sweep_tf} Likidite Alımı"
    else:
        details["sweep_level"] = None
        details["sweep_type"] = None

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
        if "XAU" in str(analysis.get("symbol", "")).upper():
            healthy = 0.4 <= atr_m5 <= 18.0
        else:
            ratio = atr_m5 / price
            healthy = 0.0002 <= ratio <= 0.01
        if healthy:
            score += weights["atr"]
            triggers.append("atr")

    # 6. Displacement (>=1.5x) & MSS / CHoCH confirmation
    has_disp, disp_ratio = _extract_displacement_for_direction(direction, analysis)
    mss_confirmed, mss_info = _extract_mss_for_direction(direction, analysis)
    details["displacement"] = has_disp
    details["displacement_ratio"] = disp_ratio
    details["mss_confirmed"] = mss_confirmed
    details["mss_info"] = mss_info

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


_BLOCK_PRIORITY = {
    "BLOCKED_NO_SWEEP": 1,
    "BLOCKED_NO_DISPLACEMENT_MSS": 2,
    "BLOCKED_COUNTER_TREND_NO_MSS": 3,
}


def _check_structural_gate(det: dict[str, Any]) -> str | None:
    """Enforce mandatory 3-stage reversal gate (Sweep + Displacement + MSS + HTF protection)."""
    if not det.get("has_sweep"):
        return "BLOCKED_NO_SWEEP"
    disp_and_mss = bool(det.get("displacement")) and bool(det.get("mss_confirmed"))
    if det.get("counter_trend_htf") and not disp_and_mss:
        return "BLOCKED_COUNTER_TREND_NO_MSS"
    if not disp_and_mss:
        return "BLOCKED_NO_DISPLACEMENT_MSS"
    return None


def evaluate_signal_candidate(
    analysis: dict[str, Any],
    settings: dict[str, Any],
    recent_signals: list[dict[str, Any]] | None = None,
    weights: dict[str, int] | None = None,
    now_utc: datetime | None = None,
    news_status: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """
    Evaluate BUY and SELL setups through the mandatory 3-stage structural reversal gate
    (Sweep -> Displacement + MSS -> HTF Counter-Trend protection), then apply score,
    High-Impact USD news blackout, same-direction PENDING guard, and cooldown filters.

    Returns (candidate, None) when approved, or (None, block_reason) when blocked.
    """
    if news_status:
        if news_status.get("news_window_blocked"):
            return None, "BLOCKED_NEWS_WINDOW"
        if news_status.get("news_blackout"):
            return None, "BLOCKED_NEWS"

    if is_blocked_asia_session(now_utc):
        return None, "BLOCKED_ASIA_SESSION"

    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    min_score = int(settings.get("signal_min_score", 80))
    rr_ratio = float(settings.get("signal_rr_ratio", 2.0))
    cooldown_min = int(settings.get("signal_cooldown_min", 45))

    starting_balance = float(settings.get("starting_balance", 100000.0))
    risk_pct = float(settings.get("signal_risk_pct", 0.5))
    max_risk_limit = abs(float(settings.get("single_trade_risk_limit", 1200.0)))
    risk_usd = round(min(starting_balance * (risk_pct / 100.0), max_risk_limit), 2)

    evaluated: list[tuple[str, int, list[str], dict[str, Any], str | None]] = []
    for d in ("BUY", "SELL"):
        sc, trigs, det = _score_direction(d, analysis, w)
        evaluated.append((d, sc, trigs, det, _check_structural_gate(det)))

    passed = [item for item in evaluated if item[4] is None]
    if not passed:
        best_reason = max(
            (item[4] for item in evaluated if item[4] is not None),
            key=lambda r: _BLOCK_PRIORITY.get(r, 0),
        )
        return None, best_reason

    # Choose highest-scoring structurally valid direction (BUY breaks exact ties)
    passed.sort(key=lambda item: (item[1], 1 if item[0] == "BUY" else 0), reverse=True)
    direction, score, triggers, det, _ = passed[0]

    if score < min_score:
        return None, "BLOCKED_LOW_SCORE"

    if round(float(det.get("displacement_ratio") or 0.0), 2) > MAX_DISPLACEMENT_RATIO:
        return None, "BLOCKED_EXCESSIVE_DISPLACEMENT"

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
        return None, "BLOCKED_INVALID_RISK"

    lot = compute_lot_size(entry, sl, risk_usd, symbol=symbol)
    disp_flag = bool(det.get("displacement"))
    disp_ratio = round(float(det.get("displacement_ratio") or 0.0), 2)
    mss_confirmed = bool(det.get("mss_confirmed"))
    sweep_level = det.get("sweep_level")
    sweep_type = det.get("sweep_type")

    label_parts = [
        p
        for p in (
            det.get("sweep_label"),
            det.get("fvg_label"),
            "Displacement" if disp_flag else None,
            "MSS" if mss_confirmed else None,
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
        "displacement_ratio": disp_ratio,
        "mss_confirmed": mss_confirmed,
        "sweep_level": float(sweep_level) if sweep_level is not None else None,
        "sweep_type": sweep_type,
        "triggers": triggers,
        "trigger_label": trigger_label,
        "session": (analysis.get("session") or {}).get("name", "Asia"),
        "news_note": (news_status or {}).get("same_day_note"),
        "news_context": (news_status or {}).get("news_context"),
    }

    if recent_signals and has_pending_same_direction(candidate, recent_signals):
        return None, "BLOCKED_PENDING_SAME_DIR"

    price_band = max(3.0, atr * 1.5) if "XAU" in symbol.upper() else max(0.001, atr * 1.5)
    if recent_signals and is_on_cooldown(candidate, recent_signals, cooldown_min=cooldown_min, price_band=price_band, now_utc=now_utc):
        return None, "BLOCKED_COOLDOWN"

    return candidate, None


TRACKED_SHADOW_BLOCK_REASONS = {
    "BLOCKED_NO_SWEEP",
    "BLOCKED_NO_DISPLACEMENT_MSS",
    "BLOCKED_COUNTER_TREND_NO_MSS",
    "BLOCKED_NEWS_WINDOW",
    "BLOCKED_EXCESSIVE_DISPLACEMENT",
    "BLOCKED_ASIA_SESSION",
}


def build_blocked_shadow_candidate(
    analysis: dict[str, Any],
    settings: dict[str, Any],
    block_reason: str,
    now_utc: datetime | None = None,
    news_status: dict[str, Any] | None = None,
    weights: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    """
    Build a shadow-tracking candidate (with standard 1:2 R:R SL/TP) when a setup is
    blocked by one of the tracked gates, without affecting live signal rules.
    """
    if block_reason not in TRACKED_SHADOW_BLOCK_REASONS:
        return None

    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    rr_ratio = float(settings.get("signal_rr_ratio", 2.0))

    evaluated: list[tuple[str, int, dict[str, Any], str | None]] = []
    for d in ("BUY", "SELL"):
        sc, _trigs, det = _score_direction(d, analysis, w)
        evaluated.append((d, sc, det, _check_structural_gate(det)))

    # Prefer the direction that specifically hit the reported block_reason
    if block_reason == "BLOCKED_EXCESSIVE_DISPLACEMENT":
        matching = [
            item
            for item in evaluated
            if item[3] is None and round(float(item[2].get("displacement_ratio") or 0.0), 2) > MAX_DISPLACEMENT_RATIO
        ]
    else:
        matching = [item for item in evaluated if item[3] == block_reason]
    pool = matching if matching else evaluated
    pool.sort(key=lambda item: (item[1], 1 if item[0] == "BUY" else 0), reverse=True)
    direction, _score, det, _gate = pool[0]

    entry = float(analysis.get("price") or 0.0)
    if entry <= 0:
        return None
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

    return {
        "timestamp_utc": (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(),
        "direction": direction,
        "block_reason": block_reason,
        "entry_price": round(entry, 2),
        "sl_price": sl,
        "tp_price": tp,
        "displacement_ratio": round(float(det.get("displacement_ratio") or 0.0), 2),
        "mss_confirmed": bool(det.get("mss_confirmed")),
        "news_context": (news_status or {}).get("news_context"),
    }


def build_signal_candidate(
    analysis: dict[str, Any],
    settings: dict[str, Any],
    recent_signals: list[dict[str, Any]] | None = None,
    weights: dict[str, int] | None = None,
    now_utc: datetime | None = None,
    news_status: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Backward-compatible wrapper returning only the approved candidate dict (or None)."""
    candidate, _ = evaluate_signal_candidate(
        analysis,
        settings,
        recent_signals=recent_signals,
        weights=weights,
        now_utc=now_utc,
        news_status=news_status,
    )
    return candidate
