from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MESSAGES = {
    "ny_open": "⏰ NY 08:20 · 10 dk sonra açılış (Limit: -$1,400)",
    "friday_close": "⚠️ Cuma Kapanış · Açık pozisyon bırakma",
}

# Map GitHub Actions UTC cron expressions to (reminder_type, expected NY UTC offset hours)
CRON_MAP: dict[str, tuple[str, int]] = {
    "20 12 * * 1-5": ("ny_open", -4),       # EDT (UTC-4)
    "20 13 * * 1-5": ("ny_open", -5),       # EST (UTC-5)
    "0 20 * * 5": ("friday_close", -4),     # EDT (UTC-4)
    "0 21 * * 5": ("friday_close", -5),     # EST (UTC-5)
}


def _get_ny_offset_hours(utc_dt: datetime) -> int:
    """Return America/New_York UTC offset (-4 EDT or -5 EST) using ZoneInfo with pure-stdlib fallback."""
    try:
        offset = utc_dt.astimezone(ZoneInfo("America/New_York")).utcoffset()
        if offset is not None:
            return int(offset.total_seconds() // 3600)
    except ZoneInfoNotFoundError:
        pass

    # US DST rule: 2nd Sunday of March 07:00 UTC -> 1st Sunday of November 06:00 UTC
    y = utc_dt.year
    mar1 = datetime(y, 3, 1, tzinfo=timezone.utc)
    dst_start = mar1 + timedelta(days=(6 - mar1.weekday()) % 7 + 7, hours=7)
    nov1 = datetime(y, 11, 1, tzinfo=timezone.utc)
    dst_end = nov1 + timedelta(days=(6 - nov1.weekday()) % 7, hours=6)
    return -4 if dst_start <= utc_dt < dst_end else -5


def resolve_reminder_type(
    event_name: str,
    cron_expr: str,
    manual_type: str,
    now_utc: datetime | None = None,
) -> str | None:
    """
    Determine which reminder should be sent.
    - For manual workflow_dispatch: always send the selected reminder_type.
    - For scheduled cron runs: verify America/New_York DST offset matches the cron trigger
      so each reminder fires exactly once per day/week regardless of summer/winter time.
    """
    if event_name == "workflow_dispatch":
        chosen = (manual_type or "ny_open").strip()
        if chosen not in MESSAGES:
            raise ValueError(f"Gecersiz reminder_type: {chosen}")
        return chosen

    rule = CRON_MAP.get((cron_expr or "").strip())
    if not rule:
        print(f"Tanimsiz cron ifadesi atlandi: {cron_expr!r}")
        return None

    reminder_type, expected_offset_hours = rule
    utc_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    actual_offset_hours = _get_ny_offset_hours(utc_dt)

    if actual_offset_hours != expected_offset_hours:
        print(
            f"DST filtresi: NY su an UTC{actual_offset_hours:+d}, "
            f"bu cron (UTC{expected_offset_hours:+d}) atlandi."
        )
        return None

    ny_now = utc_dt + timedelta(hours=actual_offset_hours)
    if reminder_type == "ny_open":
        if not (ny_now.weekday() < 5 and ny_now.hour == 8 and 15 <= ny_now.minute <= 35):
            print(
                f"Saat filtresi (ny_open): NY su an {ny_now.strftime('%a %H:%M')} — "
                "beklenen pencere (Pzt-Cum 08:15-08:35) disinda, atlandi."
            )
            return None
    elif reminder_type == "friday_close":
        if not (ny_now.weekday() == 4 and ny_now.hour == 16 and 0 <= ny_now.minute <= 45):
            print(
                f"Saat filtresi (friday_close): NY su an {ny_now.strftime('%a %H:%M')} — "
                "beklenen pencere (Cuma 16:00-16:45) disinda, atlandi."
            )
            return None

    return reminder_type


def send_telegram_message(token: str, chat_id: str, text: str) -> dict:
    """Send a Telegram message using Python's standard library only."""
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
            body = resp.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Telegram baglanti hatasi: {exc.reason}") from exc
    except (TimeoutError, OSError) as exc:
        raise RuntimeError(f"Telegram zaman asimi / ag hatasi: {exc}") from exc
    except ValueError as exc:
        raise RuntimeError(f"Telegram gecersiz JSON yaniti: {exc}") from exc


def main() -> int:
    event_name = os.getenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    cron_expr = os.getenv("GITHUB_SCHEDULE", "")
    manual_type = os.getenv("REMINDER_TYPE", "ny_open")

    reminder_type = resolve_reminder_type(event_name, cron_expr, manual_type)
    if reminder_type is None:
        return 0

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print(
            "HATA: TELEGRAM_BOT_TOKEN veya TELEGRAM_CHAT_ID GitHub Secrets icinde tanimli degil.",
            file=sys.stderr,
        )
        return 1

    text = MESSAGES[reminder_type]
    result = send_telegram_message(token, chat_id, text)
    if not result.get("ok"):
        print(f"HATA: Telegram API basarisiz yanit dondu: {result}", file=sys.stderr)
        return 1

    print(f"Basarili ({reminder_type}): Mesaj Telegram'a gonderildi.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
