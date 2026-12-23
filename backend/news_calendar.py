from __future__ import annotations

import json
import re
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
DEFAULT_WINDOW_MINUTES = 15
RECENT_CONTEXT_MINUTES = 120

TRACKED_EVENT_PATTERN = re.compile(
    r"\b("
    r"fomc|"
    r"fed|"
    r"federal funds|"
    r"cpi|"
    r"core pce|"
    r"pce|"
    r"nfp|"
    r"non[- ]?farm|"
    r"gdp|"
    r"unemployment claims|"
    r"jobless claims|"
    r"ppi|"
    r"retail sales"
    r")\b",
    re.IGNORECASE,
)

_mem_cache: dict[str, Any] = {"fetched_at": None, "events": None, "cache_path": None}


def clear_cache() -> None:
    """Clear in-memory calendar cache (useful for tests)."""
    _mem_cache["fetched_at"] = None
    _mem_cache["events"] = None
    _mem_cache["cache_path"] = None


def _safe_tz(tz_name: str) -> Any:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name == "Europe/Istanbul":
            return timezone(timedelta(hours=3))
        return timezone.utc


def _tz_label(tz_name: str) -> str:
    if tz_name == "Europe/Istanbul":
        return "IST"
    if tz_name.upper() == "UTC":
        return "UTC"
    if tz_name == "America/New_York":
        return "NY"
    return tz_name.split("/")[-1]


def _parse_event_dt(raw: str) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_tracked_usd_high(ev: dict[str, Any]) -> bool:
    country = str(ev.get("country", "")).strip().upper()
    if country != "USD":
        return False
    impact = str(ev.get("impact", "")).strip().lower()
    if impact != "high":
        return False
    title = str(ev.get("title", "")).strip()
    return bool(TRACKED_EVENT_PATTERN.search(title))


def _format_elapsed_tr(minutes: float) -> str:
    total = max(1, int(round(minutes)))
    if total >= 60:
        h, m = divmod(total, 60)
        return f"{h}sa önce" if m == 0 else f"{h}sa {m}dk önce"
    return f"{total}dk önce"


def fetch_calendar_events(
    cache_path: Path | None = None,
    ttl_hours: int = DEFAULT_CACHE_TTL_HOURS,
    timeout: int = 10,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """
    Fetch weekly Forex Factory JSON feed with 6-hour in-memory and disk cache.
    Shared cache path (`data/ff_calendar_cache.json`) avoids duplicate requests.
    """
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    ttl = timedelta(hours=max(1, ttl_hours))
    disk_cache = cache_path or DEFAULT_CACHE_PATH
    cache_key = str(disk_cache)

    # 1. In-memory cache (scoped to cache_path so tests/overrides never collide)
    mem_ts = _mem_cache.get("fetched_at")
    if (
        mem_ts is not None
        and _mem_cache.get("cache_path") == cache_key
        and _mem_cache.get("events") is not None
        and (now - mem_ts) < ttl
    ):
        return list(_mem_cache["events"])

    # 2. Disk cache
    if disk_cache.exists():
        try:
            payload = json.loads(disk_cache.read_text(encoding="utf-8"))
            cached_dt = _parse_event_dt(str(payload.get("fetched_at", "")))
            events = payload.get("events")
            if cached_dt is not None and isinstance(events, list) and (now - cached_dt) < ttl:
                _mem_cache["fetched_at"] = cached_dt
                _mem_cache["events"] = events
                _mem_cache["cache_path"] = cache_key
                return list(events)
        except Exception:
            pass

    # 3. Network fetch (free, keyless)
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
    _mem_cache["cache_path"] = cache_key
    try:
        disk_cache.parent.mkdir(parents=True, exist_ok=True)
        disk_cache.write_text(
            json.dumps({"fetched_at": now.isoformat(), "events": events}, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass
    return events


def evaluate_news_calendar(
    events: list[dict[str, Any]],
    now_utc: datetime | None = None,
    window_minutes: int = DEFAULT_WINDOW_MINUTES,
    recent_minutes: int = RECENT_CONTEXT_MINUTES,
    tz_name: str = "Europe/Istanbul",
) -> dict[str, Any]:
    """
    Evaluate tracked USD High-Impact events (FOMC, Fed, CPI, Core PCE, PCE, NFP,
    GDP, Unemployment Claims, PPI, Retail Sales):
    - `news_window_blocked`: True when within ±`window_minutes` (default ±15 min).
    - `news_context`: recent release (last 2h, e.g. 'Core PCE (2sa önce)') or
      same-day upcoming event (e.g. 'GDP (16:30 IST)').
    """
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    display_tz = _safe_tz(tz_name)
    tz_lbl = _tz_label(tz_name)
    today_local = now.astimezone(display_tz).date()
    window_sec = max(1, int(window_minutes)) * 60
    recent_sec = max(1, int(recent_minutes)) * 60

    blocking_event: dict[str, Any] | None = None
    recent_events: list[dict[str, Any]] = []
    upcoming_events: list[dict[str, Any]] = []
    today_events: list[dict[str, Any]] = []

    for ev in events:
        if not _is_tracked_usd_high(ev):
            continue
        dt_utc = _parse_event_dt(str(ev.get("date", "")))
        if dt_utc is None:
            continue

        title = str(ev.get("title", "USD High News")).strip() or "USD High News"
        dt_local = dt_utc.astimezone(display_tz)
        delta_sec = (dt_utc - now).total_seconds()  # >0 upcoming, <0 past
        abs_sec = abs(delta_sec)

        item = {
            "title": title,
            "time_utc": dt_utc.isoformat(),
            "time_local": dt_local.strftime("%H:%M"),
            "diff_minutes": round(delta_sec / 60.0, 1),
        }

        if abs_sec <= window_sec:
            if blocking_event is None or abs(item["diff_minutes"]) < abs(blocking_event["diff_minutes"]):
                blocking_event = item

        if delta_sec < 0 and abs_sec <= recent_sec:
            recent_events.append(item)
        elif delta_sec >= 0 and dt_local.date() == today_local:
            upcoming_events.append(item)

        if dt_local.date() == today_local:
            today_events.append(item)

    recent_events.sort(key=lambda x: x["time_utc"])
    upcoming_events.sort(key=lambda x: x["time_utc"])
    today_events.sort(key=lambda x: x["time_utc"])

    news_context: str | None = None
    news_context_type: str | None = None
    if recent_events:
        latest_rel = recent_events[-1]
        elapsed_min = abs(float(latest_rel["diff_minutes"]))
        news_context = f"{latest_rel['title']} ({_format_elapsed_tr(elapsed_min)})"
        news_context_type = "recent"
    elif upcoming_events:
        next_up = upcoming_events[0]
        news_context = f"{next_up['title']} ({next_up['time_local']} {tz_lbl})"
        news_context_type = "upcoming"

    return {
        "news_status": "ok",
        "news_window_blocked": blocking_event is not None,
        "news_blackout": False,  # Kept False so BLOCKED_NEWS_WINDOW never collides with BLOCKED_NEWS
        "blocking_event": blocking_event,
        "news_context": news_context,
        "news_context_type": news_context_type,
        "recent_events": recent_events,
        "upcoming_events": upcoming_events,
        "today_events": today_events,
        "same_day_note": None,
        "error": None,
    }


def check_news_calendar(
    now_utc: datetime | None = None,
    window_minutes: int = DEFAULT_WINDOW_MINUTES,
    recent_minutes: int = RECENT_CONTEXT_MINUTES,
    tz_name: str = "Europe/Istanbul",
    cache_path: Path | None = None,
    ttl_hours: int = DEFAULT_CACHE_TTL_HOURS,
    events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Safe wrapper that fails open with `news_status='unavailable'` on any error."""
    try:
        data = (
            events
            if events is not None
            else fetch_calendar_events(
                cache_path=cache_path,
                ttl_hours=ttl_hours,
                now_utc=now_utc,
            )
        )
        return evaluate_news_calendar(
            data,
            now_utc=now_utc,
            window_minutes=window_minutes,
            recent_minutes=recent_minutes,
            tz_name=tz_name,
        )
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {
            "news_status": "unavailable",
            "news_window_blocked": False,
            "news_blackout": False,
            "blocking_event": None,
            "news_context": None,
            "news_context_type": None,
            "recent_events": [],
            "upcoming_events": [],
            "today_events": [],
            "same_day_note": None,
            "error": str(exc),
        }
    except Exception as exc:
        return {
            "news_status": "unavailable",
            "news_window_blocked": False,
            "news_blackout": False,
            "blocking_event": None,
            "news_context": None,
            "news_context_type": None,
            "recent_events": [],
            "upcoming_events": [],
            "today_events": [],
            "same_day_note": None,
            "error": str(exc),
        }
