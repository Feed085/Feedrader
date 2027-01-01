from __future__ import annotations

import csv
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend import database, news_calendar, notifier, shadow_tracker, signal_engine, xauusd_analyzer
from backend.skills import mtf_regime_alignment, order_block_mitigation, tp1_breakeven

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_JOURNAL_PATH = BASE_DIR / "data" / "ai_signal_journal.csv"

JOURNAL_FIELDS = [
    "id",
    "created_at",
    "symbol",
    "direction",
    "entry",
    "sl",
    "tp",
    "lot",
    "score",
    "triggers",
    "sweep_level",
    "sweep_type",
    "displacement_ratio",
    "mss_confirmed",
    "news_context",
    "status",
    "resolved_at",
    "close_price",
    "pnl_r",
    "pnl_usd",
    "duration_minutes",
]


def get_journal_path() -> Path:
    custom = os.getenv("FEEDRADER_SIGNAL_JOURNAL_PATH", "").strip()
    path = Path(custom) if custom else DEFAULT_JOURNAL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def export_journal_csv(db_path: Path | str | None = None, journal_path: Path | None = None) -> Path:
    """Persist all ai_signals rows to the human-readable CSV shadow journal."""
    target = journal_path or get_journal_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    signals = database.list_ai_signals(limit=10000, db_path=db_path)
    signals.reverse()  # chronological in CSV

    with target.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=JOURNAL_FIELDS)
        writer.writeheader()
        for s in signals:
            writer.writerow(
                {
                    "id": s["id"],
                    "created_at": s["created_at"],
                    "symbol": s["symbol"],
                    "direction": s["direction"],
                    "entry": s["entry"],
                    "sl": s["sl"],
                    "tp": s["tp"],
                    "lot": s["lot"],
                    "score": s["score"],
                    "triggers": ",".join(s.get("triggers") or []),
                    "sweep_level": s.get("sweep_level") if s.get("sweep_level") is not None else "",
                    "sweep_type": s.get("sweep_type") or "",
                    "displacement_ratio": s.get("displacement_ratio") if s.get("displacement_ratio") is not None else "",
                    "mss_confirmed": "" if s.get("mss_confirmed") is None else ("true" if s.get("mss_confirmed") else "false"),
                    "news_context": s.get("news_context") or "",
                    "status": s["status"],
                    "resolved_at": s.get("resolved_at") or "",
                    "close_price": s.get("close_price") if s.get("close_price") is not None else "",
                    "pnl_r": s.get("pnl_r") if s.get("pnl_r") is not None else "",
                    "pnl_usd": s.get("pnl_usd") if s.get("pnl_usd") is not None else "",
                    "duration_minutes": s.get("duration_minutes") if s.get("duration_minutes") is not None else "",
                }
            )
    return target


def _fmt_duration_tr(minutes: int | None) -> str:
    m = max(0, int(minutes or 0))
    if m >= 60:
        return f"{m // 60}s {m % 60}dk"
    return f"{m}dk"


def format_new_signal_message(signal: dict[str, Any], settings: dict[str, Any]) -> tuple[str, str]:
    """Format compact mobile-friendly Telegram message for a new MT5 AI signal."""
    rr = float(settings.get("signal_rr_ratio", 2.0))
    risk_usd = float(signal["risk_usd"])
    trig = signal.get("trigger_label") or ", ".join(signal.get("triggers") or [])

    title = f"🔔 {signal['symbol']} {signal['direction']} · {signal['score']}/100 [MT5]"
    lines = [
        f"Tetik: {trig}",
    ]
    struct_line = signal_engine.format_structure_line(signal)
    if struct_line:
        lines.append(struct_line)
    news_line = signal_engine.format_news_context_line(signal)
    if news_line:
        lines.append(news_line)
    lines.append(f"Giriş {signal['entry']:.2f} | SL {signal['sl']:.2f} | TP {signal['tp']:.2f}")
    lines.append(f"Lot: {signal['lot']:.2f} (-${risk_usd:,.0f} · 1:{rr:g}R)")
    if not news_line and signal.get("news_note"):
        lines.append(signal["news_note"])
    body = "\n".join(lines)
    return title, body


def format_resolution_message(resolved: dict[str, Any], stats: dict[str, Any]) -> tuple[str, str]:
    """Format compact Telegram result message when a shadow-tracked signal closes."""
    status = resolved["status"]
    if status == "TP_HIT":
        label = "✅ TP_HIT (TUTTU)"
    elif status == "SL_HIT":
        label = "❌ SL_HIT (TUTMADI)"
    else:
        label = "⏱️ EXPIRED"

    pnl_r = float(resolved.get("pnl_r") or 0.0)
    pnl_usd = float(resolved.get("pnl_usd") or 0.0)
    r_str = f"+{pnl_r:.1f}R" if pnl_r > 0 else f"{pnl_r:.1f}R"
    usd_str = f"+${pnl_usd:,.0f}" if pnl_usd >= 0 else f"-${abs(pnl_usd):,.0f}"
    close_p = resolved.get("close_price")
    close_str = f"{float(close_p):.2f}" if close_p is not None else "-"

    title = f"{label} · {resolved['direction']} {resolved['entry']:.2f} → {close_str}"
    body = (
        f"{r_str} ({usd_str}) · {_fmt_duration_tr(resolved.get('duration_minutes'))} · "
        f"Karne: {stats['tp_hit']} TP / {stats['sl_hit']} SL (%{stats['win_rate']:.1f})"
    )
    return title, body


def evaluate_signal_resolution(
    signal: dict[str, Any],
    candles: list[dict[str, Any]],
    now_utc: datetime | None = None,
    expiry_hours: int = 24,
    rr_ratio: float = 2.0,
) -> dict[str, Any] | None:
    """
    Check candles after signal creation to determine whether TP or SL was hit first,
    or whether the signal expired. Conservative SL-first when both hit on the same candle.
    """
    created_dt = datetime.fromisoformat(signal["created_at"]).astimezone(timezone.utc)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)

    entry = float(signal["entry"])
    sl = float(signal["sl"])
    tp = float(signal["tp"])
    risk_usd = float(signal["risk_usd"])
    direction = signal["direction"]

    actual_rr = round(abs(tp - entry) / abs(entry - sl), 2) if abs(entry - sl) > 0 else rr_ratio

    for c in candles:
        c_dt = datetime.fromisoformat(c["time"]).astimezone(timezone.utc)
        # Only inspect candles opened strictly AFTER signal creation (never same/prior candle)
        # and guard against clock-shifted future timestamps.
        if c_dt <= created_dt or c_dt > now + timedelta(minutes=1):
            continue
        high = float(c["high"])
        low = float(c["low"])

        if direction == "BUY":
            hit_sl = low <= sl
            hit_tp = high >= tp
        else:
            hit_sl = high >= sl
            hit_tp = low <= tp

        if hit_sl or hit_tp:
            dur_min = max(0, int((c_dt - created_dt).total_seconds() // 60))
            if hit_sl:
                return {
                    "status": "SL_HIT",
                    "resolved_at": c_dt.isoformat(),
                    "close_price": sl,
                    "pnl_r": -1.0,
                    "pnl_usd": round(-risk_usd, 2),
                    "duration_minutes": dur_min,
                }
            return {
                "status": "TP_HIT",
                "resolved_at": c_dt.isoformat(),
                "close_price": tp,
                "pnl_r": round(actual_rr, 2),
                "pnl_usd": round(risk_usd * actual_rr, 2),
                "duration_minutes": dur_min,
            }

    if now - created_dt >= timedelta(hours=expiry_hours):
        last_close = float(candles[-1]["close"]) if candles else entry
        dur_min = max(0, int((now - created_dt).total_seconds() // 60))
        return {
            "status": "EXPIRED",
            "resolved_at": now.isoformat(),
            "close_price": round(last_close, 2),
            "pnl_r": 0.0,
            "pnl_usd": 0.0,
            "duration_minutes": dur_min,
        }

    return None


def compute_signal_stats(signals: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute overall shadow journal performance plus win-rate breakdowns by trigger combo and session."""
    total = len(signals)
    pending = sum(1 for s in signals if s["status"] == "PENDING")
    tp_hit = sum(1 for s in signals if s["status"] == "TP_HIT")
    sl_hit = sum(1 for s in signals if s["status"] == "SL_HIT")
    expired = sum(1 for s in signals if s["status"] == "EXPIRED")
    resolved_count = tp_hit + sl_hit
    win_rate = round((tp_hit / resolved_count) * 100.0, 1) if resolved_count > 0 else 0.0
    net_r = round(sum(float(s.get("pnl_r") or 0.0) for s in signals), 2)
    net_usd = round(sum(float(s.get("pnl_usd") or 0.0) for s in signals), 2)

    combo_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    session_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in signals:
        trigs = s.get("triggers") or []
        core = [t.upper() if t == "fvg" else t.title() for t in trigs if t in ("sweep", "fvg", "trend")]
        combo_key = " + ".join(core) if core else "Diğer"
        combo_buckets[combo_key].append(s)
        session_buckets[s.get("session") or "Diğer"].append(s)

    def _summarize(buckets: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        rows = []
        for label, items in buckets.items():
            wins = sum(1 for x in items if x["status"] == "TP_HIT")
            losses = sum(1 for x in items if x["status"] == "SL_HIT")
            denom = wins + losses
            rows.append(
                {
                    "label": label,
                    "total": len(items),
                    "tp_hit": wins,
                    "sl_hit": losses,
                    "win_rate": round((wins / denom) * 100.0, 1) if denom > 0 else 0.0,
                    "net_r": round(sum(float(x.get("pnl_r") or 0.0) for x in items), 2),
                }
            )
        rows.sort(key=lambda r: (r["win_rate"], r["total"]), reverse=True)
        return rows

    return {
        "total": total,
        "pending": pending,
        "tp_hit": tp_hit,
        "sl_hit": sl_hit,
        "expired": expired,
        "win_rate": win_rate,
        "net_r": net_r,
        "net_usd": net_usd,
        "by_combo": _summarize(combo_buckets),
        "by_session": _summarize(session_buckets),
    }


def resolve_pending_signals(
    candles_m5: list[dict[str, Any]],
    db_path: Path | str | None = None,
    notify: bool = True,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Resolve all PENDING signals against the provided M5 candles and send Telegram updates."""
    settings = database.get_settings(db_path)
    expiry_hours = int(settings.get("signal_expiry_hours", 24))
    rr_ratio = float(settings.get("signal_rr_ratio", 2.0))
    pending = database.list_pending_ai_signals(db_path=db_path)
    resolved_list: list[dict[str, Any]] = []

    for sig in pending:
        outcome = evaluate_signal_resolution(
            sig,
            candles_m5,
            now_utc=now_utc,
            expiry_hours=expiry_hours,
            rr_ratio=rr_ratio,
        )
        if not outcome:
            continue
        updated = database.resolve_ai_signal(
            sig["id"],
            status=outcome["status"],
            resolved_at=outcome["resolved_at"],
            close_price=outcome["close_price"],
            pnl_r=outcome["pnl_r"],
            pnl_usd=outcome["pnl_usd"],
            duration_minutes=outcome["duration_minutes"],
            db_path=db_path,
        )
        if not updated:
            continue
        resolved_list.append(updated)
        export_journal_csv(db_path=db_path)
        if notify:
            all_signals = database.list_ai_signals(limit=1000, db_path=db_path)
            stats = compute_signal_stats(all_signals)
            title, body = format_resolution_message(updated, stats)
            notifier.dispatch_notification(
                title=title,
                message=body,
                send_telegram=True,
                send_desktop=True,
                settings=settings,
            )

    return resolved_list


def run_signal_cycle(
    db_path: Path | str | None = None,
    force: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """
    Execute one full cycle:
    1. Fetch M5/M15/H1 candles from MT5.
    2. Resolve any PENDING signals against M5 candles.
    3. Analyze structure & emit new Telegram signal if score >= threshold and not on cooldown.
    """
    settings = database.get_settings(db_path)
    if not force and not settings.get("signals_enabled", True):
        return {"ok": False, "skipped": True, "message": "AI sinyal izleyicisi kapalı."}

    dt_utc = now_utc or datetime.now(timezone.utc)
    if not force and not xauusd_analyzer.is_market_open(dt_utc):
        return {"ok": False, "skipped": True, "message": "Piyasa kapalı (hafta sonu)."}

    symbol = str(settings.get("signal_symbol", "XAUUSD")).strip() or "XAUUSD"
    bundle = xauusd_analyzer.fetch_mt5_bundle(symbol)
    if not bundle:
        return {
            "ok": False,
            "connected": False,
            "symbol": symbol,
            "resolved": [],
            "new_signal": None,
            "message": f"MT5 bağlantısı yok veya {symbol} mum verisi alınamadı.",
        }

    resolved = resolve_pending_signals(bundle["M5"], db_path=db_path, notify=True, now_utc=dt_utc)
    shadow_tracker.resolve_pending_shadow_signals(bundle["M5"], db_path=db_path, now_utc=dt_utc)

    news_status = news_calendar.check_news_calendar(
        now_utc=dt_utc,
        window_minutes=15,
        tz_name=settings.get("timezone", "Europe/Istanbul"),
    )
    saved_signal = None
    blackout_msg = None
    block_reason = None
    analysis = None
    if news_status.get("news_window_blocked"):
        ev = news_status.get("blocking_event") or {}
        block_reason = "BLOCKED_NEWS_WINDOW"
        blackout_msg = f"BLOCKED_NEWS_WINDOW: {ev.get('title', 'USD High')}"
        print(blackout_msg)
        analysis = xauusd_analyzer.analyze_structure(
            bundle["M5"], bundle["M15"], bundle["H1"], symbol=symbol, now_utc=dt_utc
        )
        shadow_tracker.record_blocked_shadow_signal(
            analysis,
            settings,
            block_reason=block_reason,
            source="MT5",
            now_utc=dt_utc,
            news_status=news_status,
            db_path=db_path,
        )
    elif news_status.get("news_blackout"):
        ev = news_status.get("blocking_event") or {}
        blackout_msg = f"Skipped due to High-Impact USD News: {ev.get('title', 'USD High')}"
        block_reason = "BLOCKED_NEWS"
        print(blackout_msg)
    else:
        analysis = xauusd_analyzer.analyze_structure(
            bundle["M5"], bundle["M15"], bundle["H1"], symbol=symbol, now_utc=dt_utc
        )
        recent = database.list_ai_signals(limit=30, db_path=db_path)
        pending = database.list_pending_ai_signals(db_path=db_path)
        known_ids = {s["id"] for s in recent}
        guard_signals = recent + [s for s in pending if s["id"] not in known_ids]
        candidate, block_reason = signal_engine.evaluate_signal_candidate(
            analysis,
            settings,
            recent_signals=guard_signals,
            now_utc=dt_utc,
            news_status=news_status,
        )
        if candidate:
            saved_signal = database.create_ai_signal(candidate, db_path=db_path)
            if candidate.get("news_note"):
                saved_signal["news_note"] = candidate["news_note"]
            ob_eval = order_block_mitigation.evaluate_order_block_mitigation(
                saved_signal,
                bundle.get("M5"),
                bundle.get("M15"),
            )
            tp1_be_plan = tp1_breakeven.evaluate_tp1_breakeven_plan(saved_signal)
            mtf_eval = mtf_regime_alignment.evaluate_mtf_regime_alignment(
                saved_signal["direction"],
                candles_h4=bundle.get("H4"),
                candles_h1=bundle.get("H1"),
                candles_m15=bundle.get("M15"),
            )
            saved_signal["skill_tags"] = {
                "order_block_mitigation": ob_eval,
                "tp1_breakeven": tp1_be_plan,
                "mtf_regime_alignment": mtf_eval,
            }
            print(
                f"[MT5 AI][Skill:OB] ob_found={ob_eval['ob_found']} "
                f"ob_mitigated={ob_eval['ob_mitigated']} ob_passed={ob_eval['ob_passed']} "
                f"tf={ob_eval['ob_timeframe']} mt={ob_eval['ob_mean_threshold']}"
            )
            print(
                f"[MT5 AI][Skill:TP1-BE] tp1={tp1_be_plan['tp1_price']} "
                f"be={tp1_be_plan['be_sl_price']} tp2={tp1_be_plan['tp2_price']} "
                f"rr={tp1_be_plan['tp1_rr']} partial={tp1_be_plan['partial_close_pct']}"
            )
            print(
                f"[MT5 AI][Skill:MTF] score={mtf_eval['regime_score']} "
                f"label={mtf_eval['regime_label']} h4={mtf_eval['h4_bias']} "
                f"h1={mtf_eval['h1_bias']} m15={mtf_eval['m15_bias']} "
                f"h4_avail={mtf_eval['h4_available']} passed={mtf_eval['regime_passed']}"
            )
            export_journal_csv(db_path=db_path)
            title, body = format_new_signal_message(saved_signal, settings)
            notifier.dispatch_notification(
                title=title,
                message=body,
                send_telegram=True,
                send_desktop=True,
                settings=settings,
            )
        elif block_reason:
            print(f"[MT5 AI] {block_reason} ({symbol} @ {analysis['price']})")
            shadow_tracker.record_blocked_shadow_signal(
                analysis,
                settings,
                block_reason=block_reason,
                source="MT5",
                now_utc=dt_utc,
                news_status=news_status,
                db_path=db_path,
            )

    if blackout_msg:
        msg = blackout_msg
        analysis_summary = None
    else:
        if saved_signal:
            msg = f"Yeni sinyal bulundu ({saved_signal['direction']} {saved_signal['score']}/100)."
        elif block_reason:
            msg = f"Tarama tamamlandı ({symbol} @ {analysis['price']}). Filtre: {block_reason}."
        else:
            msg = f"Tarama tamamlandı ({symbol} @ {analysis['price']}). Eşik üzeri setup yok."
        analysis_summary = {
            "price": analysis["price"],
            "trend_h4": analysis.get("trend_h4"),
            "trend_h1": analysis["trend_h1"],
            "trend_m15": analysis["trend_m15"],
            "atr_m5": analysis["atr_m5"],
            "session": analysis["session"]["name"],
            "fvg_m5_count": analysis.get("fvg_m5_count", 0),
        }
    if resolved:
        msg += f" {len(resolved)} sinyal sonuçlandı."

    return {
        "ok": True,
        "connected": True,
        "symbol": symbol,
        "news_blackout": bool(news_status.get("news_window_blocked") or news_status.get("news_blackout")),
        "news_status": news_status.get("news_status", "unavailable"),
        "news_context": news_status.get("news_context"),
        "block_reason": block_reason,
        "analysis": analysis_summary,
        "resolved": resolved,
        "new_signal": saved_signal,
        "message": msg,
    }
