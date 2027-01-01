from __future__ import annotations

import csv
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Allow running directly via `python scripts/cloud_xauusd_bot.py`
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend import news_calendar, signal_engine, xauusd_analyzer
from backend.skills import mtf_regime_alignment, order_block_mitigation, tp1_breakeven

DEFAULT_JSON_PATH = BASE_DIR / "data" / "cloud_signal_journal.json"
DEFAULT_CSV_PATH = BASE_DIR / "data" / "cloud_signal_journal.csv"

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

GC_F_NOTE = "⚠️ Not: GC=F (altın vadeli) ile spot XAUUSD arasında küçük fiyat farkı olabilir."


def _get_settings_from_env() -> dict[str, Any]:
    return {
        "starting_balance": float(os.getenv("SIGNAL_STARTING_BALANCE", "100000")),
        "single_trade_risk_limit": float(os.getenv("SIGNAL_MAX_RISK_LIMIT", "1200")),
        "signal_risk_pct": float(os.getenv("SIGNAL_RISK_PCT", "0.5")),
        "signal_min_score": int(os.getenv("SIGNAL_MIN_SCORE", "80")),
        "signal_rr_ratio": float(os.getenv("SIGNAL_RR_RATIO", "2.0")),
        "signal_expiry_hours": int(os.getenv("SIGNAL_EXPIRY_HOURS", "24")),
        "signal_cooldown_min": int(os.getenv("SIGNAL_COOLDOWN_MIN", "45")),
        "signal_symbol": os.getenv("CLOUD_SIGNAL_SYMBOL", "GC=F").strip() or "GC=F",
    }


def _normalize_df_rows(df: Any) -> list[dict[str, Any]]:
    """Convert a yfinance pandas DataFrame (including MultiIndex columns) to OHLC dicts."""
    if df is None or getattr(df, "empty", True):
        return []

    cols = df.columns
    is_multi = hasattr(cols, "levels")
    out: list[dict[str, Any]] = []
    for idx, row in df.iterrows():
        def _val(col_name: str) -> float:
            if is_multi:
                val = row[col_name]
                return float(val.iloc[0]) if hasattr(val, "iloc") else float(val)
            return float(row[col_name])

        dt = idx.to_pydatetime() if hasattr(idx, "to_pydatetime") else datetime.fromisoformat(str(idx))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)

        out.append(
            {
                "time": dt.isoformat(),
                "open": _val("Open"),
                "high": _val("High"),
                "low": _val("Low"),
                "close": _val("Close"),
                "tick_volume": int(_val("Volume")) if "Volume" in (cols.get_level_values(0) if is_multi else cols) else 0,
            }
        )
    return out


def fetch_yfinance_bundle(symbol: str = "GC=F") -> dict[str, list[dict[str, Any]]] | None:
    """Fetch 5m, 15m, and 1h OHLC candles using yfinance (free, no API key required)."""
    try:
        import yfinance as yf  # type: ignore
    except ImportError:
        print("yfinance kurulu degil.", file=sys.stderr)
        return None

    specs = (
        ("M5", "5m", "5d"),
        ("M15", "15m", "1mo"),
        ("H1", "1h", "1mo"),
    )
    bundle: dict[str, list[dict[str, Any]]] = {}
    for label, interval, period in specs:
        try:
            df = yf.download(
                tickers=symbol,
                period=period,
                interval=interval,
                progress=False,
                auto_adjust=False,
            )
            candles = _normalize_df_rows(df)
            if not candles:
                print(f"yfinance {symbol} {interval} verisi bos dondu.", file=sys.stderr)
                return None
            bundle[label] = candles
        except Exception as exc:
            print(f"yfinance {symbol} {interval} hatasi: {exc}", file=sys.stderr)
            return None
    return bundle


def fetch_twelvedata_bundle(symbol: str = "XAU/USD") -> dict[str, list[dict[str, Any]]] | None:
    """Primary spot XAU/USD source via Twelve Data when TWELVE_DATA_API_KEY is configured."""
    api_key = os.getenv("TWELVE_DATA_API_KEY", "").strip()
    if not api_key:
        return None

    bundle: dict[str, list[dict[str, Any]]] = {}
    for label, interval, outputsize in (("M5", "5min", 250), ("M15", "15min", 150), ("H1", "1h", 120)):
        url = (
            f"https://api.twelvedata.com/time_series?symbol={symbol}"
            f"&interval={interval}&outputsize={outputsize}&timezone=UTC&apikey={api_key}"
        )
        try:
            with urllib.request.urlopen(url, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("status") == "error":
                print(f"Twelve Data {interval} API hatasi: {data.get('message', data)}", file=sys.stderr)
                return None
            values = data.get("values") or []
            if not values:
                return None
            values.reverse()
            candles = []
            for v in values:
                dt = datetime.fromisoformat(v["datetime"]).replace(tzinfo=timezone.utc)
                candles.append(
                    {
                        "time": dt.isoformat(),
                        "open": float(v["open"]),
                        "high": float(v["high"]),
                        "low": float(v["low"]),
                        "close": float(v["close"]),
                        "tick_volume": 0,
                    }
                )
            bundle[label] = candles
        except Exception as exc:
            print(f"Twelve Data {interval} hatasi: {exc}", file=sys.stderr)
            return None
    return bundle


def load_journal(json_path: Path = DEFAULT_JSON_PATH) -> list[dict[str, Any]]:
    if not json_path.exists():
        return []
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_journal(
    signals: list[dict[str, Any]],
    json_path: Path = DEFAULT_JSON_PATH,
    csv_path: Path = DEFAULT_CSV_PATH,
) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(signals, indent=2, ensure_ascii=False), encoding="utf-8")

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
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


def send_telegram_message(text: str) -> bool:
    """Send Telegram message using stdlib urllib.request (skips silently if dry_run/missing token)."""
    if os.getenv("CLOUD_DRY_RUN", "").lower() in ("1", "true", "yes"):
        print(f"[DRY_RUN Telegram]\n{text}\n")
        return True

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("UYARI: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID tanimli degil; mesaj atlandi.", file=sys.stderr)
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("ok"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        print(f"Telegram gonderim hatasi: {exc}", file=sys.stderr)
        return False


def compute_stats(signals: list[dict[str, Any]]) -> dict[str, Any]:
    tp_hit = sum(1 for s in signals if s["status"] == "TP_HIT")
    sl_hit = sum(1 for s in signals if s["status"] == "SL_HIT")
    expired = sum(1 for s in signals if s["status"] == "EXPIRED")
    pending = sum(1 for s in signals if s["status"] == "PENDING")
    denom = tp_hit + sl_hit
    return {
        "total": len(signals),
        "pending": pending,
        "tp_hit": tp_hit,
        "sl_hit": sl_hit,
        "expired": expired,
        "win_rate": round((tp_hit / denom) * 100.0, 1) if denom > 0 else 0.0,
    }


def evaluate_signal_resolution(
    signal: dict[str, Any],
    candles: list[dict[str, Any]],
    now_utc: datetime,
    expiry_hours: int = 24,
    rr_ratio: float = 2.0,
) -> dict[str, Any] | None:
    """Resolve a PENDING signal against candles (conservative SL-first on same-bar touch)."""
    created_dt = datetime.fromisoformat(signal["created_at"]).astimezone(timezone.utc)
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
        if c_dt <= created_dt or c_dt > now_utc + timedelta(minutes=1):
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

    if now_utc - created_dt >= timedelta(hours=expiry_hours):
        last_close = float(candles[-1]["close"]) if candles else entry
        dur_min = max(0, int((now_utc - created_dt).total_seconds() // 60))
        return {
            "status": "EXPIRED",
            "resolved_at": now_utc.isoformat(),
            "close_price": round(last_close, 2),
            "pnl_r": 0.0,
            "pnl_usd": 0.0,
            "duration_minutes": dur_min,
        }
    return None


def _fmt_duration(minutes: int | None) -> str:
    m = max(0, int(minutes or 0))
    return f"{m // 60}s {m % 60}dk" if m >= 60 else f"{m}dk"


def format_new_signal_text(signal: dict[str, Any], settings: dict[str, Any]) -> str:
    rr = float(settings["signal_rr_ratio"])
    risk_usd = float(signal["risk_usd"])
    src_tag = "Spot" if signal.get("source") == "twelvedata" else "GC=F"
    trig = signal.get("trigger_label") or ", ".join(signal.get("triggers") or [])
    lines = [
        f"🔔 {signal['symbol']} {signal['direction']} · {signal['score']}/100 [{src_tag}]",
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
    return "\n".join(lines)


def format_resolution_text(sig: dict[str, Any], stats: dict[str, Any]) -> str:
    status = sig["status"]
    if status == "TP_HIT":
        header = "✅ TP_HIT (TUTTU)"
    elif status == "SL_HIT":
        header = "❌ SL_HIT (TUTMADI)"
    else:
        header = "⏱️ EXPIRED"

    pnl_r = float(sig.get("pnl_r") or 0.0)
    pnl_usd = float(sig.get("pnl_usd") or 0.0)
    r_str = f"+{pnl_r:.1f}R" if pnl_r > 0 else f"{pnl_r:.1f}R"
    usd_str = f"+${pnl_usd:,.0f}" if pnl_usd >= 0 else f"-${abs(pnl_usd):,.0f}"
    return (
        f"{header} · {sig['direction']} {sig['entry']:.2f} → {float(sig['close_price']):.2f}\n"
        f"{r_str} ({usd_str}) · {_fmt_duration(sig.get('duration_minutes'))} · "
        f"Karne: {stats['tp_hit']} TP / {stats['sl_hit']} SL (%{stats['win_rate']:.1f})"
    )


def run_cloud_cycle(
    bundle: dict[str, list[dict[str, Any]]] | None = None,
    json_path: Path = DEFAULT_JSON_PATH,
    csv_path: Path = DEFAULT_CSV_PATH,
    settings: dict[str, Any] | None = None,
    now_utc: datetime | None = None,
    notify_fn: Any = None,
    force_market_open: bool = False,
) -> dict[str, Any]:
    """Run one complete cloud shadow-tracking + analysis cycle."""
    cfg = settings or _get_settings_from_env()
    dt_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    send_fn = notify_fn or send_telegram_message

    if not force_market_open and not xauusd_analyzer.is_market_open(dt_utc):
        return {"ok": True, "skipped": True, "changed": False, "message": "Piyasa kapali (hafta sonu)."}

    data_source = "injected"
    data_bundle = bundle
    if data_bundle is None:
        td_bundle = fetch_twelvedata_bundle("XAU/USD")
        if td_bundle:
            data_bundle = td_bundle
            data_source = "twelvedata"
        else:
            yf_bundle = fetch_yfinance_bundle(cfg["signal_symbol"])
            if yf_bundle:
                data_bundle = yf_bundle
                data_source = "yfinance"
    if not data_bundle:
        return {"ok": False, "skipped": False, "changed": False, "source": None, "message": "Bulut veri kaynagindan mum verisi alinamadi."}

    signals = load_journal(json_path)
    changed = False
    resolved_items: list[dict[str, Any]] = []

    # 1. Resolve PENDING signals first
    for sig in signals:
        if sig.get("status") != "PENDING":
            continue
        outcome = evaluate_signal_resolution(
            sig,
            data_bundle["M5"],
            now_utc=dt_utc,
            expiry_hours=int(cfg["signal_expiry_hours"]),
            rr_ratio=float(cfg["signal_rr_ratio"]),
        )
        if not outcome:
            continue
        sig.update(outcome)
        changed = True
        resolved_items.append(sig)
        stats = compute_stats(signals)
        send_fn(format_resolution_text(sig, stats))

    # 2. Check High-Impact USD news window (±15 min)
    news_status = news_calendar.check_news_calendar(
        now_utc=dt_utc,
        window_minutes=15,
        tz_name=os.getenv("DEFAULT_TIMEZONE", "Europe/Istanbul"),
    )
    analysis = xauusd_analyzer.analyze_structure(
        data_bundle["M5"],
        data_bundle["M15"],
        data_bundle["H1"],
        symbol="XAUUSD",
        now_utc=dt_utc,
    )
    if news_status.get("news_window_blocked") or news_status.get("news_blackout"):
        ev = news_status.get("blocking_event") or {}
        if news_status.get("news_window_blocked"):
            block_reason = "BLOCKED_NEWS_WINDOW"
            skip_msg = f"BLOCKED_NEWS_WINDOW: {ev.get('title', 'USD High')}"
        else:
            block_reason = "BLOCKED_NEWS"
            skip_msg = f"Skipped due to High-Impact USD News: {ev.get('title', 'USD High')}"
        print(skip_msg)
        if changed:
            save_journal(signals, json_path=json_path, csv_path=csv_path)
        return {
            "ok": True,
            "skipped": True,
            "news_blackout": True,
            "news_status": news_status.get("news_status", "unavailable"),
            "news_context": news_status.get("news_context"),
            "block_reason": block_reason,
            "changed": changed,
            "source": data_source,
            "price": analysis["price"],
            "trend_h4": analysis.get("trend_h4"),
            "trend_h1": analysis["trend_h1"],
            "trend_m15": analysis["trend_m15"],
            "session": analysis["session"]["name"],
            "resolved": resolved_items,
            "new_signal": None,
            "message": skip_msg,
            "stats": compute_stats(signals),
        }

    # 3. Analyze fresh candles for new signal candidate (include ALL PENDING signals)
    pending_sigs = [s for s in signals if s.get("status") == "PENDING"]
    recent_tail = signals[-30:]
    pending_ids = {s["id"] for s in pending_sigs}
    guard_signals = pending_sigs + [s for s in recent_tail if s["id"] not in pending_ids]
    candidate, block_reason = signal_engine.evaluate_signal_candidate(
        analysis,
        cfg,
        recent_signals=guard_signals,
        now_utc=dt_utc,
        news_status=news_status,
    )

    new_signal = None
    if candidate:
        next_id = max((int(s["id"]) for s in signals), default=0) + 1
        sym_label = "XAU/USD" if data_source == "twelvedata" else f"XAUUSD ({cfg['signal_symbol']})"
        new_signal = {
            "id": next_id,
            "created_at": candidate["created_at"],
            "symbol": sym_label,
            "source": data_source,
            "direction": candidate["direction"],
            "entry": candidate["entry"],
            "sl": candidate["sl"],
            "tp": candidate["tp"],
            "risk_usd": candidate["risk_usd"],
            "lot": candidate["lot"],
            "score": candidate["score"],
            "displacement": bool(candidate.get("displacement")),
            "displacement_ratio": candidate.get("displacement_ratio"),
            "mss_confirmed": candidate.get("mss_confirmed"),
            "sweep_level": candidate.get("sweep_level"),
            "sweep_type": candidate.get("sweep_type"),
            "triggers": candidate["triggers"],
            "trigger_label": candidate["trigger_label"],
            "session": candidate["session"],
            "news_note": candidate.get("news_note"),
            "news_context": candidate.get("news_context"),
            "status": "PENDING",
            "resolved_at": None,
            "close_price": None,
            "pnl_r": None,
            "pnl_usd": None,
            "duration_minutes": None,
        }
        ob_eval = order_block_mitigation.evaluate_order_block_mitigation(
            new_signal,
            data_bundle.get("M5"),
            data_bundle.get("M15"),
        )
        tp1_be_plan = tp1_breakeven.evaluate_tp1_breakeven_plan(new_signal)
        mtf_eval = mtf_regime_alignment.evaluate_mtf_regime_alignment(
            new_signal["direction"],
            candles_h4=data_bundle.get("H4"),
            candles_h1=data_bundle.get("H1"),
            candles_m15=data_bundle.get("M15"),
        )
        new_signal["skill_tags"] = {
            "order_block_mitigation": ob_eval,
            "tp1_breakeven": tp1_be_plan,
            "mtf_regime_alignment": mtf_eval,
        }
        print(
            f"[Cloud AI][Skill:OB] ob_found={ob_eval['ob_found']} "
            f"ob_mitigated={ob_eval['ob_mitigated']} ob_passed={ob_eval['ob_passed']} "
            f"tf={ob_eval['ob_timeframe']} mt={ob_eval['ob_mean_threshold']}"
        )
        print(
            f"[Cloud AI][Skill:TP1-BE] tp1={tp1_be_plan['tp1_price']} "
            f"be={tp1_be_plan['be_sl_price']} tp2={tp1_be_plan['tp2_price']} "
            f"rr={tp1_be_plan['tp1_rr']} partial={tp1_be_plan['partial_close_pct']}"
        )
        print(
            f"[Cloud AI][Skill:MTF] score={mtf_eval['regime_score']} "
            f"label={mtf_eval['regime_label']} h4={mtf_eval['h4_bias']} "
            f"h1={mtf_eval['h1_bias']} m15={mtf_eval['m15_bias']} "
            f"h4_avail={mtf_eval['h4_available']} passed={mtf_eval['regime_passed']}"
        )
        signals.append(new_signal)
        changed = True
        send_fn(format_new_signal_text(new_signal, cfg))
    elif block_reason:
        print(f"[Cloud AI] {block_reason} ({data_source} @ {analysis['price']})")

    if changed:
        save_journal(signals, json_path=json_path, csv_path=csv_path)

    return {
        "ok": True,
        "skipped": False,
        "changed": changed,
        "source": data_source,
        "news_status": news_status.get("news_status", "unavailable"),
        "news_context": news_status.get("news_context"),
        "block_reason": block_reason,
        "skill_tags": new_signal["skill_tags"] if new_signal else None,
        "price": analysis["price"],
        "trend_h4": analysis.get("trend_h4"),
        "trend_h1": analysis["trend_h1"],
        "trend_m15": analysis["trend_m15"],
        "session": analysis["session"]["name"],
        "resolved": resolved_items,
        "new_signal": new_signal,
        "stats": compute_stats(signals),
    }


def main() -> int:
    event_name = os.getenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    force_open = event_name == "workflow_dispatch"
    res = run_cloud_cycle(force_market_open=force_open)
    print(json.dumps({k: v for k, v in res.items() if k != "resolved"}, ensure_ascii=False, indent=2, default=str))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
