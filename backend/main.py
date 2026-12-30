from __future__ import annotations

import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import bem_rules, database, mt5_sync, notifier, scheduler, shadow_tracker, signal_tracker, stop_autopsy

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

load_dotenv(BASE_DIR / ".env", override=False)


def get_db_path() -> Path:
    custom = os.getenv("FEEDRADER_DB_PATH", "").strip()
    return Path(custom) if custom else database.DEFAULT_DB_PATH


def get_screenshots_dir() -> Path:
    custom = os.getenv("FEEDRADER_SCREENSHOTS_DIR", "").strip()
    path = Path(custom) if custom else database.SCREENSHOTS_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


class TradeUpdatePayload(BaseModel):
    notes: str | None = None
    tags: list[str] | None = None
    risk_amount: float | None = None
    rr_ratio: float | None = None


class DailyNotePayload(BaseModel):
    note: str = ""
    tags: list[str] = Field(default_factory=list)


class SettingsPayload(BaseModel):
    starting_balance: float | None = None
    profit_target: float | None = None
    recommended_trades_min: int | None = None
    recommended_trades_target: int | None = None
    daily_loss_personal: float | None = None
    daily_loss_bem: float | None = None
    weekly_loss_limit: float | None = None
    max_trailing_dd_bem: float | None = None
    max_trailing_dd_personal: float | None = None
    single_trade_risk_limit: float | None = None
    consistency_limit_pct: float | None = None
    consecutive_loss_limit: int | None = None
    timezone: str | None = None
    auto_sync_interval_min: int | None = None
    notifications_enabled: bool | None = None
    telegram_notifications_enabled: bool | None = None
    desktop_notifications_enabled: bool | None = None
    trade_summary_notifications: bool | None = None
    signals_enabled: bool | None = None
    signal_symbol: str | None = None
    signal_min_score: int | None = None
    signal_risk_pct: float | None = None
    signal_rr_ratio: float | None = None
    signal_scan_interval_min: int | None = None
    signal_expiry_hours: int | None = None
    signal_cooldown_min: int | None = None


class SignalTogglePayload(BaseModel):
    enabled: bool | None = None


class ReminderPayload(BaseModel):
    name: str
    message: str
    cron_days: str = "mon-fri"
    hour: int = Field(ge=0, le=23)
    minute: int = Field(ge=0, le=59)
    timezone: str = "America/New_York"
    enabled: bool = True
    send_telegram: bool = True
    send_desktop: bool = True


class ReminderUpdatePayload(BaseModel):
    name: str | None = None
    message: str | None = None
    cron_days: str | None = None
    hour: int | None = Field(default=None, ge=0, le=23)
    minute: int | None = Field(default=None, ge=0, le=59)
    timezone: str | None = None
    enabled: bool | None = None
    send_telegram: bool | None = None
    send_desktop: bool | None = None


class NotificationTestPayload(BaseModel):
    title: str = "FeedRader — Test Bildirimi"
    message: str = "✅ Telegram ve Windows masaüstü bildirim bağlantısı başarıyla çalışıyor!"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db_path = get_db_path()
    database.init_db(db_path)
    get_screenshots_dir()

    # Auto-sync closed trades from MT5 on startup (safe if terminal is closed)
    sync_res = await asyncio.to_thread(mt5_sync.sync_mt5_trades, db_path, False)
    app.state.last_startup_sync = sync_res
    if sync_res.get("ok"):
        await asyncio.to_thread(
            notifier.evaluate_and_notify_alerts,
            db_path,
            sync_res.get("new_trade_ids"),
        )

    scheduler.start_scheduler(db_path)
    try:
        yield
    finally:
        scheduler.stop_scheduler()


app = FastAPI(title="FeedRader", version="1.0.0", lifespan=lifespan)


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {"ok": True, "app": "FeedRader"}


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    db_path = get_db_path()
    settings = database.get_settings(db_path)
    mt5_info = mt5_sync.get_mt5_status()
    token, chat_id = notifier.get_telegram_config()
    trades = database.list_trades(db_path=db_path)
    has_demo = any(t.get("is_demo") for t in trades)
    return {
        "app": "FeedRader",
        "mt5": mt5_info,
        "last_sync_time": settings.get("last_sync_time"),
        "telegram_configured": bool(token and chat_id),
        "trade_count": len(trades),
        "has_demo_data": has_demo,
    }


@app.post("/api/sync")
def api_sync(full_resync: bool = False) -> dict[str, Any]:
    db_path = get_db_path()
    res = mt5_sync.sync_mt5_trades(db_path=db_path, full_resync=full_resync)
    alerts = []
    if res.get("ok"):
        alerts = notifier.evaluate_and_notify_alerts(
            db_path=db_path, new_trade_ids=res.get("new_trade_ids")
        )
    res["alerts_triggered"] = alerts
    return res


@app.get("/api/dashboard")
def api_dashboard(month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$")) -> dict[str, Any]:
    db_path = get_db_path()
    settings = database.get_settings(db_path)
    tz = ZoneInfo(settings.get("timezone", "Europe/Istanbul"))
    target_month = month or datetime.now(tz).strftime("%Y-%m")

    all_trades = database.list_trades(db_path=db_path)
    daily_notes = database.list_daily_notes_for_month(target_month, db_path=db_path)
    screenshots = database.list_screenshots(month_prefix=target_month, db_path=db_path)

    bem = bem_rules.compute_bem_status(all_trades, settings)
    cal = bem_rules.build_calendar_month(all_trades, daily_notes, screenshots, target_month, settings)
    return {
        "month": target_month,
        "bem": bem,
        "calendar": cal,
        "settings": settings,
    }


@app.get("/api/day/{date_str}")
def api_get_day(date_str: str) -> dict[str, Any]:
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Geçersiz tarih formatı (YYYY-MM-DD).") from exc

    db_path = get_db_path()
    settings = database.get_settings(db_path)
    risk_limit = abs(float(settings.get("single_trade_risk_limit", 60.0)))
    trades = database.list_trades(db_path=db_path, date_str=date_str)
    all_screenshots = database.list_screenshots(date_str=date_str, db_path=db_path)

    ss_by_trade: dict[int, list[dict[str, Any]]] = {}
    day_screenshots: list[dict[str, Any]] = []
    for s in all_screenshots:
        item = {**s, "url": f"/{s['file_path']}"}
        if s.get("trade_id"):
            ss_by_trade.setdefault(int(s["trade_id"]), []).append(item)
        else:
            day_screenshots.append(item)

    enriched_trades = []
    for t in trades:
        violated = bem_rules.is_trade_risk_violated(t, risk_limit)
        enriched_trades.append(
            {
                **t,
                "risk_violated": violated,
                "screenshots": ss_by_trade.get(t["id"], []),
            }
        )

    net_profit = round(sum(float(t["net_profit"]) for t in trades), 2)
    wins = sum(1 for t in trades if float(t["net_profit"]) > 0)
    win_rate = round((wins / len(trades)) * 100.0, 1) if trades else 0.0
    daily_note = database.get_daily_note(date_str, db_path=db_path)

    return {
        "date": date_str,
        "net_profit": net_profit,
        "trade_count": len(trades),
        "wins": wins,
        "losses": sum(1 for t in trades if float(t["net_profit"]) < 0),
        "win_rate": win_rate,
        "risk_limit": risk_limit,
        "trades": enriched_trades,
        "daily_note": daily_note,
        "day_screenshots": day_screenshots,
    }


@app.put("/api/day/{date_str}")
def api_update_day(date_str: str, payload: DailyNotePayload) -> dict[str, Any]:
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Geçersiz tarih formatı (YYYY-MM-DD).") from exc

    db_path = get_db_path()
    cleaned_tags = [t.strip() for t in payload.tags if t.strip()]
    return database.upsert_daily_note(date_str, payload.note, cleaned_tags, db_path=db_path)


@app.put("/api/trades/{trade_id}")
def api_update_trade(trade_id: int, payload: TradeUpdatePayload) -> dict[str, Any]:
    db_path = get_db_path()
    kwargs: dict[str, Any] = {}
    if payload.notes is not None:
        kwargs["notes"] = payload.notes
    if payload.tags is not None:
        kwargs["tags"] = [t.strip() for t in payload.tags if t.strip()]
    if "risk_amount" in payload.model_fields_set:
        kwargs["risk_amount"] = payload.risk_amount
    if "rr_ratio" in payload.model_fields_set:
        kwargs["rr_ratio"] = payload.rr_ratio

    updated = database.update_trade_journal(trade_id, db_path=db_path, **kwargs)
    if not updated:
        raise HTTPException(status_code=404, detail="İşlem bulunamadı.")

    settings = database.get_settings(db_path)
    risk_limit = abs(float(settings.get("single_trade_risk_limit", 60.0)))
    return {
        **updated,
        "risk_violated": bem_rules.is_trade_risk_violated(updated, risk_limit),
    }


@app.post("/api/screenshots")
async def api_upload_screenshot(
    file: UploadFile = File(...),
    trade_id: int | None = Form(default=None),
    date: str | None = Form(default=None),
) -> dict[str, Any]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Dosya adı boş.")

    ext = Path(file.filename).suffix.lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise HTTPException(
            status_code=400,
            detail="Sadece PNG, JPG, JPEG veya WEBP ekran görüntüsü yüklenebilir.",
        )

    db_path = get_db_path()
    target_date = date
    if trade_id is not None:
        trade = database.get_trade(trade_id, db_path=db_path)
        if not trade:
            raise HTTPException(status_code=404, detail="İşlem bulunamadı.")
        target_date = target_date or trade["assigned_date"]

    month_folder = (target_date[:7] if target_date and len(target_date) >= 7 else datetime.now(timezone.utc).strftime("%Y-%m"))
    ss_root = get_screenshots_dir()
    target_dir = ss_root / month_folder
    target_dir.mkdir(parents=True, exist_ok=True)

    prefix = f"trade_{trade_id}" if trade_id is not None else f"day_{target_date or 'note'}"
    filename = f"{prefix}_{uuid.uuid4().hex[:10]}{ext}"
    dest_path = target_dir / filename

    content = await file.read()
    if len(content) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Dosya boyutu 15 MB sınırını aşıyor.")
    dest_path.write_bytes(content)

    rel_path = f"screenshots/{month_folder}/{filename}"
    record = database.add_screenshot(
        file_path=rel_path,
        original_name=file.filename,
        trade_id=trade_id,
        date_str=target_date,
        db_path=db_path,
    )
    return {**record, "url": f"/{rel_path}"}


@app.delete("/api/screenshots/{screenshot_id}")
def api_delete_screenshot(screenshot_id: int) -> dict[str, Any]:
    db_path = get_db_path()
    deleted = database.delete_screenshot(screenshot_id, db_path=db_path)
    if not deleted:
        raise HTTPException(status_code=404, detail="Ekran görüntüsü bulunamadı.")

    rel = deleted["file_path"]
    if rel.startswith("screenshots/"):
        rel_sub = rel[len("screenshots/") :]
        disk_path = get_screenshots_dir() / rel_sub
        if disk_path.exists() and disk_path.is_file():
            disk_path.unlink()
    return {"ok": True, "deleted_id": screenshot_id}


@app.get("/api/analytics")
def api_analytics() -> dict[str, Any]:
    db_path = get_db_path()
    settings = database.get_settings(db_path)
    trades = database.list_trades(db_path=db_path)
    return bem_rules.build_analytics(trades, settings)


@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    return database.get_settings(get_db_path())


@app.put("/api/settings")
def api_update_settings(payload: SettingsPayload) -> dict[str, Any]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if "timezone" in updates:
        try:
            ZoneInfo(updates["timezone"])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Geçersiz saat dilimi.") from exc
    db_path = get_db_path()
    updated = database.update_settings(updates, db_path=db_path)
    if any(k in updates for k in ("auto_sync_interval_min", "signals_enabled", "signal_scan_interval_min")) and scheduler.scheduler.running:
        scheduler.reload_scheduler_jobs(db_path)
    return updated


@app.get("/api/signals")
def api_list_signals(limit: int = Query(default=100, ge=1, le=1000)) -> dict[str, Any]:
    db_path = get_db_path()
    settings = database.get_settings(db_path)
    all_signals = database.list_ai_signals(limit=1000, db_path=db_path)
    stats = signal_tracker.compute_signal_stats(all_signals)
    return {
        "enabled": bool(settings.get("signals_enabled", True)),
        "symbol": str(settings.get("signal_symbol", "XAUUSD")),
        "min_score": int(settings.get("signal_min_score", 80)),
        "scan_interval_min": int(settings.get("signal_scan_interval_min", 3)),
        "risk_pct": float(settings.get("signal_risk_pct", 0.5)),
        "rr_ratio": float(settings.get("signal_rr_ratio", 2.0)),
        "journal_path": str(signal_tracker.get_journal_path()),
        "stats": stats,
        "signals": all_signals[:limit],
    }


@app.post("/api/signals/scan")
def api_scan_signals() -> dict[str, Any]:
    return signal_tracker.run_signal_cycle(db_path=get_db_path(), force=True)


@app.post("/api/signals/toggle")
def api_toggle_signals(payload: SignalTogglePayload | None = None) -> dict[str, Any]:
    db_path = get_db_path()
    settings = database.get_settings(db_path)
    current = bool(settings.get("signals_enabled", True))
    new_val = (not current) if (payload is None or payload.enabled is None) else bool(payload.enabled)
    database.update_settings({"signals_enabled": new_val}, db_path=db_path)
    if scheduler.scheduler.running:
        scheduler.reload_scheduler_jobs(db_path)
    return {"ok": True, "enabled": new_val}


@app.get("/api/shadow-summary")
def api_shadow_summary(limit: int = Query(default=100, ge=1, le=1000)) -> dict[str, Any]:
    db_path = get_db_path()
    summary = shadow_tracker.compute_shadow_summary(db_path=db_path)
    signals = database.list_shadow_signals(limit=limit, db_path=db_path)
    return {
        "summary": summary,
        "csv_path": str(shadow_tracker.get_shadow_csv_path()),
        "signals": signals,
    }


@app.get("/api/stop-autopsy")
def api_stop_autopsy() -> dict[str, Any]:
    return stop_autopsy.run_stop_autopsy(db_path=get_db_path())


@app.get("/api/reminders")
def api_list_reminders() -> list[dict[str, Any]]:
    return database.list_reminders(get_db_path())


@app.post("/api/reminders")
def api_create_reminder(payload: ReminderPayload) -> dict[str, Any]:
    db_path = get_db_path()
    created = database.create_reminder(payload.model_dump(), db_path=db_path)
    if scheduler.scheduler.running:
        scheduler.reload_scheduler_jobs(db_path)
    return created


@app.put("/api/reminders/{reminder_id}")
def api_update_reminder(reminder_id: int, payload: ReminderUpdatePayload) -> dict[str, Any]:
    db_path = get_db_path()
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    updated = database.update_reminder(reminder_id, updates, db_path=db_path)
    if not updated:
        raise HTTPException(status_code=404, detail="Hatırlatıcı bulunamadı.")
    if scheduler.scheduler.running:
        scheduler.reload_scheduler_jobs(db_path)
    return updated


@app.delete("/api/reminders/{reminder_id}")
def api_delete_reminder(reminder_id: int) -> dict[str, Any]:
    db_path = get_db_path()
    deleted = database.delete_reminder(reminder_id, db_path=db_path)
    if not deleted:
        raise HTTPException(status_code=404, detail="Hatırlatıcı bulunamadı.")
    if scheduler.scheduler.running:
        scheduler.reload_scheduler_jobs(db_path)
    return {"ok": True}


@app.post("/api/reminders/{reminder_id}/test")
def api_test_reminder(reminder_id: int) -> dict[str, Any]:
    db_path = get_db_path()
    reminder = database.get_reminder(reminder_id, db_path=db_path)
    if not reminder:
        raise HTTPException(status_code=404, detail="Hatırlatıcı bulunamadı.")
    settings = database.get_settings(db_path)
    res = notifier.dispatch_notification(
        title=f"FeedRader — {reminder['name']} (Test)",
        message=reminder["message"],
        send_telegram=reminder["send_telegram"],
        send_desktop=reminder["send_desktop"],
        settings=settings,
        ignore_global_toggle=True,
    )
    return {"ok": True, "channels": res}


@app.post("/api/notifications/test")
def api_test_notification(payload: NotificationTestPayload) -> dict[str, Any]:
    settings = database.get_settings(get_db_path())
    res = notifier.dispatch_notification(
        title=payload.title,
        message=payload.message,
        send_telegram=True,
        send_desktop=True,
        settings=settings,
        ignore_global_toggle=True,
    )
    return {"ok": True, "channels": res}


@app.post("/api/demo/seed")
def api_seed_demo_data() -> dict[str, Any]:
    """Seed realistic closed trades (including partial closes & midnight splits) for testing."""
    db_path = get_db_path()
    settings = database.get_settings(db_path)
    tz_name = settings.get("timezone", "Europe/Istanbul")
    tz = ZoneInfo(tz_name)
    now_local = datetime.now(tz)

    # Anchor demo trades within current month so calendar heatmap shows immediately
    base_day = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    if base_day.day < 8:
        start_anchor = base_day.replace(day=1)
    else:
        start_anchor = base_day - timedelta(days=min(12, base_day.day - 1))

    def _make_utc_pair(day_offset: int, open_h: int, open_m: int, dur_mins: int) -> tuple[datetime, datetime]:
        o_local = start_anchor + timedelta(days=day_offset, hours=open_h, minutes=open_m)
        c_local = o_local + timedelta(minutes=dur_mins)
        return o_local.astimezone(timezone.utc), c_local.astimezone(timezone.utc)

    specs = [
        # Day 0: Good NY breakout + partial close (deal_count=3)
        (900001, "XAUUSD", "BUY", 0.15, 2635.20, 2644.80, 0, 15, 40, 95, 134.0, -3.5, 0.0, 130.5, 3, 2.2, ["#PlanaSadık", "#NYSession"], "Açılış likiditesi sonrası temiz retest girişi."),
        (900002, "EURUSD", "SELL", 0.25, 1.05420, 1.05280, 0, 10, 30, 55, 35.0, -1.75, 0.0, 33.25, 2, 1.4, ["#LondonSession", "#PlanaSadık"], "Londra seansında yapı kırılımı."),
        # Day 1: Loss day with FOMO + Early Exit
        (900003, "NAS100", "BUY", 0.10, 21450.0, 21415.0, 1, 16, 45, 25, -35.0, -1.2, 0.0, -36.2, 2, -1.0, ["#FOMO", "#NYSession"], "Mum kapanışı beklemeden acele giriş."),
        (900004, "XAUUSD", "SELL", 0.12, 2648.50, 2652.10, 1, 18, 10, 35, -43.2, -2.1, 0.0, -45.3, 2, -1.1, ["#FOMO", "#HaberGünü"], "Veri sonrası ters momentumda stop."),
        # Day 2: Midnight split example (22:45 -> 03:30 next day, assigned to day 3!)
        (900005, "GBPUSD", "BUY", 0.20, 1.26100, 1.26540, 2, 22, 45, 285, 88.0, -1.4, -1.8, 84.8, 2, 2.4, ["#PlanaSadık", "#LondonSession"], "Gece yarısını geçen işlem (ertesi güne atanır)."),
        # Day 4: Risk violation (> $60 loss)
        (900006, "XAUUSD", "BUY", 0.20, 2660.00, 2656.60, 4, 15, 35, 18, -68.0, -2.8, 0.0, -70.8, 2, -1.5, ["#FOMO", "#HaberGünü"], "Lot boyutu aşıldı -> tek işlem $60 limit ihlali!"),
        # Day 5: Recovery & Asia + London trades
        (900007, "USDJPY", "SELL", 0.20, 153.400, 153.050, 5, 4, 20, 75, 45.6, -1.4, 0.0, 44.2, 2, 1.6, ["#PlanaSadık"], "Asya seansı direnç dönüşü."),
        (900008, "EURUSD", "BUY", 0.30, 1.05120, 1.05310, 5, 11, 15, 65, 57.0, -2.1, 0.0, 54.9, 2, 1.8, ["#LondonSession", "#PlanaSadık"], "Güzel momentum takibi."),
        # Day 6: Early exit small win + NY continuation
        (900009, "XAUUSD", "SELL", 0.15, 2655.00, 2653.40, 6, 15, 50, 15, 24.0, -2.1, 0.0, 21.9, 2, 0.6, ["#ErkenÇıkış", "#NYSession"], "TP'ye gitmeden erken kapattım."),
        (900010, "NAS100", "BUY", 0.12, 21510.0, 21580.0, 6, 17, 5, 80, 84.0, -1.5, 0.0, 82.5, 2, 2.3, ["#PlanaSadık", "#NYSession"], "Öğleden sonra trend devamı."),
    ]

    inserted = 0
    scale = max(1.0, float(settings.get("starting_balance", 100000.0)) / 5000.0)
    for (
        pos_id, symbol, direction, vol, entry_p, exit_p,
        day_off, open_h, open_m, dur_mins, gross, comm, swap, net,
        deal_cnt, rr, tags, note
    ) in specs:
        open_utc, close_utc = _make_utc_pair(day_off, open_h, open_m, dur_mins)
        assigned = mt5_sync.compute_assigned_date(open_utc, close_utc, tz_name)
        session = mt5_sync.classify_session(open_utc)
        scaled_gross = round(gross * scale, 2)
        scaled_comm = round(comm * scale, 2)
        scaled_swap = round(swap * scale, 2)
        scaled_net = round(net * scale, 2)

        trade_obj = {
            "position_id": pos_id,
            "symbol": symbol,
            "direction": direction,
            "volume": round(vol * scale, 2),
            "entry_price": entry_p,
            "exit_price": exit_p,
            "open_time": open_utc.isoformat(),
            "close_time": close_utc.isoformat(),
            "duration_seconds": dur_mins * 60,
            "assigned_date": assigned,
            "session": session,
            "gross_profit": scaled_gross,
            "commission": scaled_comm,
            "swap": scaled_swap,
            "fee": 0.0,
            "net_profit": scaled_net,
            "risk_amount": abs(scaled_net) if scaled_net < 0 else round(abs(scaled_net) / max(rr, 0.5), 2),
            "rr_ratio": rr,
            "notes": note,
            "tags": tags,
            "deal_count": deal_cnt,
            "raw_deals": [],
            "is_demo": True,
        }
        database.upsert_trade(trade_obj, db_path=db_path)
        inserted += 1

    # Add a sample daily note
    sample_day = (start_anchor + timedelta(days=1)).date().isoformat()
    database.upsert_daily_note(
        sample_day,
        "Demo Gün Notu: İlk iki kayıp sonrası kurallara uyup masadan kalktım.",
        ["#FOMO", "#HaberGünü"],
        db_path=db_path,
    )

    return {"ok": True, "seeded_count": inserted, "message": f"{inserted} adet örnek işlem yüklendi."}


@app.delete("/api/demo/clear")
def api_clear_demo_data() -> dict[str, Any]:
    res = database.clear_demo_data(get_db_path())
    return {"ok": True, **res}


# Serve screenshots statically from /screenshots
@app.get("/screenshots/{month}/{filename}")
def serve_screenshot(month: str, filename: str) -> FileResponse:
    if ".." in month or ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Geçersiz dosya yolu.")
    file_path = get_screenshots_dir() / month / filename
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Ekran görüntüsü bulunamadı.")
    return FileResponse(file_path)


# Serve frontend assets & SPA entry
if FRONTEND_DIR.exists():
    @app.get("/")
    def serve_index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html")

    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
