from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

from backend import bem_rules, database

try:
    from winotify import Notification, audio
except ImportError:
    Notification = None  # type: ignore
    audio = None  # type: ignore

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env() -> None:
    env_file = BASE_DIR / ".env"
    if env_file.exists():
        load_dotenv(env_file, override=False)


def get_telegram_config() -> tuple[str, str]:
    """Return (bot_token, chat_id) from environment/.env."""
    _load_env()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    return token, chat_id


def send_telegram_message(text: str) -> dict[str, Any]:
    """Send a message via the Telegram Bot API."""
    token, chat_id = get_telegram_config()
    if not token or not chat_id:
        return {
            "ok": False,
            "skipped": True,
            "detail": "TELEGRAM_BOT_TOKEN veya TELEGRAM_CHAT_ID .env dosyasında tanımlı değil.",
        }

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(url, json={"chat_id": chat_id, "text": text})
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            if resp.status_code == 200 and data.get("ok"):
                return {"ok": True, "detail": "Telegram mesajı gönderildi."}
            return {
                "ok": False,
                "detail": f"Telegram API hatası ({resp.status_code}): {data.get('description', resp.text)}",
            }
    except Exception as exc:
        return {"ok": False, "detail": f"Telegram bağlantı hatası: {exc}"}


def send_desktop_notification(title: str, message: str) -> dict[str, Any]:
    """Display a local Windows toast notification via winotify."""
    if Notification is None:
        return {"ok": False, "skipped": True, "detail": "winotify kütüphanesi kurulu değil."}
    try:
        toast = Notification(
            app_id="FeedRader",
            title=title,
            msg=message,
            duration="short",
        )
        if audio is not None:
            toast.set_audio(audio.Default, loop=False)
        toast.show()
        return {"ok": True, "detail": "Windows bildirimi gösterildi."}
    except Exception as exc:
        return {"ok": False, "detail": f"Windows bildirimi hatası: {exc}"}


def dispatch_notification(
    title: str,
    message: str,
    send_telegram: bool = True,
    send_desktop: bool = True,
    settings: dict[str, Any] | None = None,
    ignore_global_toggle: bool = False,
) -> dict[str, Any]:
    """Send notifications across enabled channels."""
    cfg = settings or database.get_settings()
    if not ignore_global_toggle and not cfg.get("notifications_enabled", True):
        return {"ok": False, "skipped": True, "detail": "Bildirimler Ayarlar'dan kapalı."}

    results: dict[str, Any] = {}
    if send_telegram and (ignore_global_toggle or cfg.get("telegram_notifications_enabled", True)):
        results["telegram"] = send_telegram_message(f"{title}\n\n{message}")
    if send_desktop and (ignore_global_toggle or cfg.get("desktop_notifications_enabled", True)):
        results["desktop"] = send_desktop_notification(title, message)

    return results


def _send_once(
    alert_key: str,
    alert_type: str,
    title: str,
    message: str,
    db_path: Path | str | None,
    settings: dict[str, Any],
) -> dict[str, Any] | None:
    """Send alert only if alert_key has not been sent before."""
    if database.has_alert_been_sent(alert_key, db_path=db_path):
        return None
    dispatch_res = dispatch_notification(
        title=title,
        message=message,
        send_telegram=True,
        send_desktop=True,
        settings=settings,
    )
    database.record_alert_sent(alert_key, alert_type, message, db_path=db_path)
    return {
        "alert_key": alert_key,
        "alert_type": alert_type,
        "title": title,
        "message": message,
        "channels": dispatch_res,
    }


def evaluate_and_notify_alerts(
    db_path: Path | str | None = None,
    new_trade_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    """
    Evaluate closed-trade BEM rules and send non-spamming Telegram + Windows alerts
    when thresholds are breached.
    """
    settings = database.get_settings(db_path)
    trades = database.list_trades(db_path=db_path)
    if not trades:
        return []

    status = bem_rules.compute_bem_status(trades, settings)
    triggered: list[dict[str, Any]] = []
    today_str = status["today"]
    week_start = status["week_start"]

    # 1. Daily Personal Loss (-$70)
    if status["daily_personal_breached"]:
        res = _send_once(
            alert_key=f"daily_personal:{today_str}",
            alert_type="daily_personal",
            title="FeedRader — Kişisel Günlük Limit Uyarısı",
            message=(
                f"⚠️ Bugünkü kapanmış net zararınız ${status['daily_pnl']:.2f} "
                f"(Kişisel limit: ${status['daily_loss_personal']:.2f}). Bugünlük durmayı düşünün."
            ),
            db_path=db_path,
            settings=settings,
        )
        if res:
            triggered.append(res)

    # 2. Daily BEM Loss (-$150)
    if status["daily_bem_breached"]:
        res = _send_once(
            alert_key=f"daily_bem:{today_str}",
            alert_type="daily_bem",
            title="FeedRader — BEM Günlük Limit İhlali!",
            message=(
                f"🚨 Bugünkü kapanmış net zararınız ${status['daily_pnl']:.2f} "
                f"(BEM limiti: ${status['daily_loss_bem']:.2f}) seviyesini aştı!"
            ),
            db_path=db_path,
            settings=settings,
        )
        if res:
            triggered.append(res)

    # 3. Weekly Loss (-$150)
    if status["weekly_limit_breached"]:
        res = _send_once(
            alert_key=f"weekly_limit:{week_start}",
            alert_type="weekly_limit",
            title="FeedRader — Haftalık Zarar Limiti Uyarısı",
            message=(
                f"🛑 Bu haftaki kapanmış net zararınız ${status['weekly_pnl']:.2f} "
                f"(Haftalık limit: ${status['weekly_loss_limit']:.2f}). Haftayı kapatıp analiz yapın."
            ),
            db_path=db_path,
            settings=settings,
        )
        if res:
            triggered.append(res)

    # 4. Consecutive Loss Streak (4 losses)
    if status["consecutive_loss_breached"]:
        ordered = sorted(trades, key=lambda t: (t["close_time"], t["id"]))
        streak_start_id = ordered[-status["current_losing_streak"]]["position_id"]
        res = _send_once(
            alert_key=f"consec_loss:{streak_start_id}:{status['consecutive_loss_limit']}",
            alert_type="consecutive_loss",
            title="FeedRader — Ardışık Kayıp Alarmı",
            message=(
                f"🧠 {status['current_losing_streak']} üst üste kayıp! "
                "Ara ver, intikam işlemi açma."
            ),
            db_path=db_path,
            settings=settings,
        )
        if res:
            triggered.append(res)

    # 5. Single-trade risk > $60 (%1.2)
    check_ids = set(new_trade_ids) if new_trade_ids is not None else {
        t["id"] for t in trades if t["assigned_date"] == today_str
    }
    risk_limit = abs(float(settings.get("single_trade_risk_limit", 60.0)))
    for t in trades:
        if t["id"] not in check_ids:
            continue
        if bem_rules.is_trade_risk_violated(t, risk_limit):
            res = _send_once(
                alert_key=f"trade_risk:{t['position_id']}",
                alert_type="trade_risk",
                title="FeedRader — Tek İşlem Risk İhlali",
                message=(
                    f"❗ {t['symbol']} ({t['direction']}) pozisyonunda "
                    f"kapanmış sonuç ${t['net_profit']:.2f} (Limit: -${risk_limit:.2f} / %1,2)."
                ),
                db_path=db_path,
                settings=settings,
            )
            if res:
                triggered.append(res)

    # 6. Trailing Drawdown alarms
    if status["trailing_dd_personal_breached"]:
        res = _send_once(
            alert_key=f"trailing_dd_personal:{status['high_water_mark']}",
            alert_type="trailing_dd_personal",
            title="FeedRader — Trailing DD Kişisel Alarm",
            message=(
                f"⚠️ Zirveden (${status['high_water_mark']:.2f}) düşüş "
                f"${status['current_trailing_dd']:.2f} (Alarm: ${status['max_trailing_dd_personal']:.2f})."
            ),
            db_path=db_path,
            settings=settings,
        )
        if res:
            triggered.append(res)

    if status["trailing_dd_bem_breached"]:
        res = _send_once(
            alert_key=f"trailing_dd_bem:{status['high_water_mark']}",
            alert_type="trailing_dd_bem",
            title="FeedRader — BEM Max Trailing DD İhlali!",
            message=(
                f"🚨 Zirveden (${status['high_water_mark']:.2f}) düşüş "
                f"${status['current_trailing_dd']:.2f} (BEM Limit: ${status['max_trailing_dd_bem']:.2f})!"
            ),
            db_path=db_path,
            settings=settings,
        )
        if res:
            triggered.append(res)

    # 7. Per-trade summary notifications for newly synced closed trades
    if settings.get("trade_summary_notifications", True) and new_trade_ids:
        new_trades = [t for t in trades if t["id"] in set(new_trade_ids)]
        if len(new_trades) > 5:
            # Bulk initial sync: send one digest instead of flooding Telegram
            total_new_pnl = sum(float(t["net_profit"]) for t in new_trades)
            sign = "+" if total_new_pnl >= 0 else "-"
            batch_key = f"trade_batch:{new_trades[0]['position_id']}:{new_trades[-1]['position_id']}"
            res = _send_once(
                alert_key=batch_key,
                alert_type="trade_summary_batch",
                title=f"FeedRader — {len(new_trades)} Yeni İşlem Senkronize Edildi",
                message=(
                    f"📥 {len(new_trades)} kapanmış işlem eklendi ({sign}${abs(total_new_pnl):.2f}).\n"
                    f"Güncel Bakiye: ${status['current_balance']:,.2f}"
                ),
                db_path=db_path,
                settings=settings,
            )
            if res:
                triggered.append(res)
        else:
            for t in new_trades:
                net_val = float(t["net_profit"])
                icon = "✅" if net_val >= 0 else "🔴"
                net_str = f"+${net_val:.2f}" if net_val >= 0 else f"-${abs(net_val):.2f}"
                d_val = float(status["daily_pnl"])
                d_str = f"+${d_val:.2f}" if d_val >= 0 else f"-${abs(d_val):.2f}"
                res = _send_once(
                    alert_key=f"trade_summary:{t['position_id']}",
                    alert_type="trade_summary",
                    title=f"FeedRader — İşlem Kapandı ({t['symbol']} {t['direction']})",
                    message=(
                        f"{icon} {t['symbol']} {t['direction']} ({t['volume']} lot)\n"
                        f"Sonuç: {net_str} | Günlük: {d_str}\n"
                        f"Bakiye: ${status['current_balance']:,.2f}"
                    ),
                    db_path=db_path,
                    settings=settings,
                )
                if res:
                    triggered.append(res)

    return triggered
