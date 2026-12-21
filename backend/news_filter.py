from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FEED_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_PATH = BASE_DIR / "data" / "ff_calendar_cache.json"
DEFAULT_CACHE_TTL_HOURS = 6

_mem_cache: dict[str, Any] = {"fetched_at": None, "events": None}


def _safe_tz(tz_name: str) -> Any:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name == "Europe/Istanbul":
            return timezone(timedelta(hours=3))
        return timezone.utc


def _parse_event_dt(raw: str) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def fetch_calendar_events(
    cache_path: Path | None = None,
    ttl_hours: int = DEFAULT_CACHE_TTL_HOURS,
    timeout: int = 10,
) -> list[dict[str, Any]]:
    """Fetch weekly economic calendar JSON with in-memory and disk caching."""
    now = datetime.now(timezone.utc)
    ttl = timedelta(hours=max(1, ttl_hours))
    disk_cache = cache_path or DEFAULT_CACHE_PATH

    # 1. In-memory cache
    mem_ts = _mem_cache.get("fetched_at")
    if mem_ts is not None and _mem_cache.get("events") is not None and (now - mem_ts) < ttl:
        return list(_mem_cache["events"])

    # 2. Disk cache
    if disk_cache.exists():
        try:
            payload = json.loads(disk_cache.read_text(encoding="utf-8"))
            cached_dt = _parse_event_dt(payload.get("fetched_at", ""))
            events = payload.get("events")
            if cached_dt is not None and isinstance(events, list) and (now - cached_dt) < ttl:
                _mem_cache["fetched_at"] = cached_dt
                _mem_cache["events"] = events
                return list(events)
        except Exception:
            pass

    # 3. Network fetch
    req = urllib.request.Request(
        FEED_URL,
        headers={"User-Agent": "FeedRader/1.0"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw_text = resp.read().decode("utf-8")
        events = json.loads(raw_text)
        if not isinstance(events, list):
            raise ValueError("Beklenmeyen takvim JSON formati.")

    _mem_cache["fetched_at"] = now
    _mem_cache["events"] = events
    try:
        disk_cache.parent.mkdir(parents=True, exist_ok=True)
        disk_cache.write_text(
            json.dumps({"fetched_at": now.isoformat(), "events": events}, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass
    return events


def evaluate_usd_news(
    events: list[dict[str, Any]],
    now_utc: datetime | None = None,
    window_minutes: int = 30,
    tz_name: str = "Europe/Istanbul",
) -> dict[str, Any]:
    """
    Filter events to `country == 'USD'` and `impact == 'High'`.
    - Sets `news_blackout = True` when within ±`window_minutes` of any USD High event.
    - Builds single-line `same_day_note` when there is a USD High event on the same day.
    """
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    display_tz = _safe_tz(tz_name)
    today_local = now.astimezone(display_tz).date()
    window_sec = max(1, int(window_minutes)) * 60

    blocking_event: dict[str, Any] | None = None
    today_events: list[dict[str, Any]] = []

    for ev in events:
        if str(ev.get("country", "")).strip().upper() != "USD":
            continue
        if str(ev.get("impact", "")).strip().lower() != "high":
            continue
        dt_utc = _parse_event_dt(str(ev.get("date", "")))
        if dt_utc is None:
            continue

        title = str(ev.get("title", "USD High News")).strip() or "USD High News"
        dt_local = dt_utc.astimezone(display_tz)
        diff_sec = abs((now - dt_utc).total_seconds())
        item = {
            "title": title,
            "time_utc": dt_utc.isoformat(),
            "time_local": dt_local.strftime("%H:%M"),
            "diff_minutes": round((dt_utc - now).total_seconds() / 60.0, 1),
        }

        if diff_sec <= window_sec:
            if blocking_event is None or abs(item["diff_minutes"]) < abs(blocking_event["diff_minutes"]):
                blocking_event = item

        if dt_local.date() == today_local:
            today_events.append(item)

    today_events.sort(key=lambda x: x["time_utc"])
    same_day_note = None
    if today_events:
        first = today_events[0]
        if len(today_events) == 1:
            same_day_note = f"⚠️ Haber Notu: Bugün {first['time_local']} {first['title']} (USD High)"
        else:
            joined = ", ".join(f"{e['time_local']} {e['title']}" for e in today_events[:3])
            same_day_note = f"⚠️ Haber Notu: Bugün {joined} (USD High)"

    return {
        "news_blackout": blocking_event is not None,
        "blocking_event": blocking_event,
        "today_events": today_events,
        "same_day_note": same_day_note,
        "error": None,
    }


def check_usd_news(
    now_utc: datetime | None = None,
    window_minutes: int = 30,
    tz_name: str = "Europe/Istanbul",
    cache_path: Path | None = None,
    events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Safe wrapper that never crashes the bot on network or JSON errors."""
    try:
        data = events if events is not None else fetch_calendar_events(cache_path=cache_path)
        return evaluate_usd_news(data, now_utc=now_utc, window_minutes=window_minutes, tz_name=tz_name)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {
            "news_blackout": False,
            "blocking_event": None,
            "today_events": [],
            "same_day_note": None,
            "error": str(exc),
        }
    except Exception as exc:
        return {
            "news_blackout": False,
            "blocking_event": None,
            "today_events": [],
            "same_day_note": None,
            "error": str(exc),
        }
