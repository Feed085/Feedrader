from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from backend import database, mt5_sync, notifier, signal_tracker

logger = logging.getLogger("feedrader.scheduler")

scheduler = AsyncIOScheduler()


def _resolve_timezone(tz_name: str) -> ZoneInfo:
    """Resolve IANA timezone name with safe fallback."""
    aliases = {
        "UTC-5": "Etc/GMT+5",
        "EST": "America/New_York",
        "UTC+3": "Europe/Istanbul",
    }
    resolved = aliases.get(tz_name, tz_name)
    try:
        return ZoneInfo(resolved)
    except Exception:
        return ZoneInfo("America/New_York")


async def _run_reminder_job(reminder_id: int, db_path: Path | str | None = None) -> None:
    reminder = database.get_reminder(reminder_id, db_path=db_path)
    if not reminder or not reminder["enabled"]:
        return

    settings = database.get_settings(db_path=db_path)
    await asyncio.to_thread(
        notifier.dispatch_notification,
        f"FeedRader — {reminder['name']}",
        reminder["message"],
        reminder["send_telegram"],
        reminder["send_desktop"],
        settings,
        False,
    )
    database.mark_reminder_triggered(reminder_id, db_path=db_path)


async def _run_auto_sync_job(db_path: Path | str | None = None) -> None:
    res = await asyncio.to_thread(mt5_sync.sync_mt5_trades, db_path, False)
    if res.get("ok"):
        await asyncio.to_thread(
            notifier.evaluate_and_notify_alerts,
            db_path,
            res.get("new_trade_ids"),
        )


async def _run_signal_scan_job(db_path: Path | str | None = None) -> None:
    try:
        await asyncio.to_thread(signal_tracker.run_signal_cycle, db_path, False)
    except Exception as exc:
        logger.exception("AI sinyal tarama hatası: %s", exc)


def reload_scheduler_jobs(db_path: Path | str | None = None) -> list[dict[str, Any]]:
    """Synchronize APScheduler jobs with enabled reminders, auto-sync, and AI signal scanner."""
    for job in list(scheduler.get_jobs()):
        if job.id.startswith("reminder_") or job.id in ("mt5_auto_sync", "ai_signal_scan"):
            scheduler.remove_job(job.id)

    reminders = database.list_reminders(db_path=db_path)
    scheduled: list[dict[str, Any]] = []

    for r in reminders:
        if not r["enabled"]:
            continue
        tz = _resolve_timezone(r["timezone"])
        trigger = CronTrigger(
            day_of_week=r["cron_days"] or "*",
            hour=int(r["hour"]),
            minute=int(r["minute"]),
            timezone=tz,
        )
        job_id = f"reminder_{r['id']}"
        scheduler.add_job(
            _run_reminder_job,
            trigger=trigger,
            id=job_id,
            args=[r["id"], db_path],
            replace_existing=True,
            misfire_grace_time=120,
        )
        scheduled.append({"id": job_id, "name": r["name"], "timezone": str(tz)})

    settings = database.get_settings(db_path=db_path)
    interval_min = int(settings.get("auto_sync_interval_min", 5) or 0)
    if interval_min > 0:
        scheduler.add_job(
            _run_auto_sync_job,
            trigger=IntervalTrigger(minutes=interval_min),
            id="mt5_auto_sync",
            args=[db_path],
            replace_existing=True,
            misfire_grace_time=60,
        )

    signal_interval = int(settings.get("signal_scan_interval_min", 3) or 0)
    if settings.get("signals_enabled", True) and signal_interval > 0:
        scheduler.add_job(
            _run_signal_scan_job,
            trigger=IntervalTrigger(minutes=signal_interval),
            id="ai_signal_scan",
            args=[db_path],
            replace_existing=True,
            misfire_grace_time=60,
        )

    return scheduled


def start_scheduler(db_path: Path | str | None = None) -> None:
    """Start APScheduler if not already running and load jobs."""
    if not scheduler.running:
        scheduler.start()
    reload_scheduler_jobs(db_path=db_path)


def stop_scheduler() -> None:
    """Shutdown APScheduler gracefully."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
