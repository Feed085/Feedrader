from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
DEFAULT_DB_PATH = DATA_DIR / "trades.db"

DEFAULT_SETTINGS: dict[str, Any] = {
    "starting_balance": 100000.0,
    "profit_target": 9000.0,
    "recommended_trades_min": 50,
    "recommended_trades_target": 100,
    "daily_loss_personal": -1400.0,
    "daily_loss_bem": -3000.0,
    "weekly_loss_limit": -3000.0,
    "max_trailing_dd_bem": -6000.0,
    "max_trailing_dd_personal": -3000.0,
    "single_trade_risk_limit": 1200.0,
    "consistency_limit_pct": 35.0,
    "consecutive_loss_limit": 4,
    "timezone": os.getenv("DEFAULT_TIMEZONE", "Europe/Istanbul"),
    "auto_sync_interval_min": 5,
    "notifications_enabled": True,
    "telegram_notifications_enabled": True,
    "desktop_notifications_enabled": True,
    "trade_summary_notifications": True,
    "signals_enabled": True,
    "signal_symbol": os.getenv("SIGNAL_SYMBOL", "XAUUSD"),
    "signal_min_score": 80,
    "signal_risk_pct": 0.5,
    "signal_rr_ratio": 2.0,
    "signal_scan_interval_min": 3,
    "signal_expiry_hours": 24,
    "signal_cooldown_min": 45,
    "last_sync_time": None,
}

DEFAULT_REMINDERS = [
    {
        "name": "New York 08:30 Strateji Alarmı",
        "message": "⏰ 10 dk sonra New York 08:30 strateji penceresi açılıyor. Günlük limitin ve planın hazır mı?",
        "cron_days": "mon-fri",
        "hour": 8,
        "minute": 20,
        "timezone": "America/New_York",
        "enabled": 1,
        "send_telegram": 1,
        "send_desktop": 1,
        "is_default": 1,
    },
    {
        "name": "Cuma Kapanış Uyarısı",
        "message": "🔔 Cuma piyasa kapanışına 30 dk kaldı! Hafta sonu açık pozisyon bırakmamak için işlemlerini kontrol et.",
        "cron_days": "fri",
        "hour": 16,
        "minute": 30,
        "timezone": "America/New_York",
        "enabled": 1,
        "send_telegram": 1,
        "send_desktop": 1,
        "is_default": 1,
    },
]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def ensure_data_dirs(db_path: Path | str | None = None) -> Path:
    """Ensure data, screenshots, and parent DB directories exist."""
    resolved_db = Path(db_path) if db_path else DEFAULT_DB_PATH
    resolved_db.parent.mkdir(parents=True, exist_ok=True)
    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    return resolved_db


@contextmanager
def get_connection(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection with row access and foreign keys enabled."""
    resolved = ensure_data_dirs(db_path)
    conn = sqlite3.connect(str(resolved), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | str | None = None) -> None:
    """Initialize SQLite tables, default settings, and default reminders."""
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                position_id INTEGER UNIQUE NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL CHECK(direction IN ('BUY', 'SELL')),
                volume REAL NOT NULL,
                entry_price REAL NOT NULL,
                exit_price REAL NOT NULL,
                open_time TEXT NOT NULL,
                close_time TEXT NOT NULL,
                duration_seconds INTEGER NOT NULL DEFAULT 0,
                assigned_date TEXT NOT NULL,
                session TEXT NOT NULL DEFAULT 'New York',
                gross_profit REAL NOT NULL DEFAULT 0.0,
                commission REAL NOT NULL DEFAULT 0.0,
                swap REAL NOT NULL DEFAULT 0.0,
                fee REAL NOT NULL DEFAULT 0.0,
                net_profit REAL NOT NULL DEFAULT 0.0,
                risk_amount REAL,
                rr_ratio REAL,
                notes TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                deal_count INTEGER NOT NULL DEFAULT 2,
                raw_deals_json TEXT NOT NULL DEFAULT '[]',
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_trades_assigned_date ON trades(assigned_date);
            CREATE INDEX IF NOT EXISTS idx_trades_close_time ON trades(close_time);

            CREATE TABLE IF NOT EXISTS daily_notes (
                date TEXT PRIMARY KEY,
                note TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS screenshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_id INTEGER REFERENCES trades(id) ON DELETE CASCADE,
                date TEXT,
                file_path TEXT NOT NULL,
                original_name TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_screenshots_trade_id ON screenshots(trade_id);
            CREATE INDEX IF NOT EXISTS idx_screenshots_date ON screenshots(date);

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                message TEXT NOT NULL,
                cron_days TEXT NOT NULL DEFAULT 'mon-fri',
                hour INTEGER NOT NULL,
                minute INTEGER NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'America/New_York',
                enabled INTEGER NOT NULL DEFAULT 1,
                send_telegram INTEGER NOT NULL DEFAULT 1,
                send_desktop INTEGER NOT NULL DEFAULT 1,
                is_default INTEGER NOT NULL DEFAULT 0,
                last_triggered_at TEXT
            );

            CREATE TABLE IF NOT EXISTS alert_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alert_key TEXT UNIQUE NOT NULL,
                alert_type TEXT NOT NULL,
                message TEXT NOT NULL,
                sent_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ai_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL CHECK(direction IN ('BUY', 'SELL')),
                entry REAL NOT NULL,
                sl REAL NOT NULL,
                tp REAL NOT NULL,
                risk_usd REAL NOT NULL,
                lot REAL NOT NULL,
                score INTEGER NOT NULL,
                triggers TEXT NOT NULL DEFAULT '[]',
                trigger_label TEXT NOT NULL DEFAULT '',
                session TEXT NOT NULL DEFAULT '',
                sweep_level REAL,
                sweep_type TEXT,
                displacement_ratio REAL,
                mss_confirmed INTEGER,
                news_context TEXT,
                status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING', 'TP_HIT', 'SL_HIT', 'EXPIRED')),
                resolved_at TEXT,
                close_price REAL,
                pnl_r REAL,
                pnl_usd REAL,
                duration_minutes INTEGER,
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_ai_signals_status ON ai_signals(status);
            CREATE INDEX IF NOT EXISTS idx_ai_signals_created_at ON ai_signals(created_at);

            CREATE TABLE IF NOT EXISTS shadow_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp_utc TEXT NOT NULL,
                source TEXT NOT NULL,
                direction TEXT NOT NULL CHECK(direction IN ('BUY', 'SELL')),
                block_reason TEXT NOT NULL,
                entry_price REAL NOT NULL,
                sl_price REAL NOT NULL,
                tp_price REAL NOT NULL,
                displacement_ratio REAL,
                mss_confirmed INTEGER,
                news_context TEXT,
                status TEXT NOT NULL DEFAULT 'SHADOW_PENDING' CHECK(status IN ('SHADOW_PENDING', 'SHADOW_TP_HIT', 'SHADOW_SL_HIT')),
                exit_price REAL,
                resolved_at_utc TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_shadow_signals_status ON shadow_signals(status);
            CREATE INDEX IF NOT EXISTS idx_shadow_signals_ts ON shadow_signals(timestamp_utc);
            """
        )

        # Backward-compatible schema migration for existing ai_signals tables
        existing_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(ai_signals)").fetchall()
        }
        for col_name, col_type in (
            ("sweep_level", "REAL"),
            ("sweep_type", "TEXT"),
            ("displacement_ratio", "REAL"),
            ("mss_confirmed", "INTEGER"),
            ("news_context", "TEXT"),
        ):
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE ai_signals ADD COLUMN {col_name} {col_type}")

        # Seed default settings if absent
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (k, json.dumps(v)),
            )

        # Seed default reminders once
        seeded_row = conn.execute(
            "SELECT value FROM settings WHERE key = '_reminders_seeded'"
        ).fetchone()
        if not seeded_row:
            for item in DEFAULT_REMINDERS:
                conn.execute(
                    """
                    INSERT INTO reminders (
                        name, message, cron_days, hour, minute, timezone,
                        enabled, send_telegram, send_desktop, is_default
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["name"],
                        item["message"],
                        item["cron_days"],
                        item["hour"],
                        item["minute"],
                        item["timezone"],
                        item["enabled"],
                        item["send_telegram"],
                        item["send_desktop"],
                        item["is_default"],
                    ),
                )
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('_reminders_seeded', 'true')"
            )


def _deserialize_trade(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["tags"] = json.loads(d.get("tags") or "[]")
    except json.JSONDecodeError:
        d["tags"] = []
    try:
        d["raw_deals"] = json.loads(d.get("raw_deals_json") or "[]")
    except json.JSONDecodeError:
        d["raw_deals"] = []
    d.pop("raw_deals_json", None)
    d["is_demo"] = bool(d.get("is_demo", 0))
    return d


def get_settings(db_path: Path | str | None = None) -> dict[str, Any]:
    """Return all user-facing settings merged with defaults."""
    result = dict(DEFAULT_SETTINGS)
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        for row in rows:
            key = row["key"]
            if key.startswith("_"):
                continue
            try:
                result[key] = json.loads(row["value"])
            except json.JSONDecodeError:
                result[key] = row["value"]
    return result


def update_settings(updates: dict[str, Any], db_path: Path | str | None = None) -> dict[str, Any]:
    """Persist partial or full settings updates and return updated settings."""
    allowed = set(DEFAULT_SETTINGS.keys())
    with get_connection(db_path) as conn:
        for k, v in updates.items():
            if k in allowed:
                conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    (k, json.dumps(v)),
                )
    return get_settings(db_path)


def upsert_trade(trade: dict[str, Any], db_path: Path | str | None = None) -> int:
    """Insert or update a closed position trade by position_id, preserving user notes/tags/risk."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT id, notes, tags, risk_amount, rr_ratio FROM trades WHERE position_id = ?",
            (trade["position_id"],),
        ).fetchone()

        if existing:
            conn.execute(
                """
                UPDATE trades SET
                    symbol = ?,
                    direction = ?,
                    volume = ?,
                    entry_price = ?,
                    exit_price = ?,
                    open_time = ?,
                    close_time = ?,
                    duration_seconds = ?,
                    assigned_date = ?,
                    session = ?,
                    gross_profit = ?,
                    commission = ?,
                    swap = ?,
                    fee = ?,
                    net_profit = ?,
                    deal_count = ?,
                    raw_deals_json = ?,
                    is_demo = ?,
                    updated_at = ?
                WHERE position_id = ?
                """,
                (
                    trade["symbol"],
                    trade["direction"],
                    trade["volume"],
                    trade["entry_price"],
                    trade["exit_price"],
                    trade["open_time"],
                    trade["close_time"],
                    trade["duration_seconds"],
                    trade["assigned_date"],
                    trade["session"],
                    trade["gross_profit"],
                    trade["commission"],
                    trade["swap"],
                    trade["fee"],
                    trade["net_profit"],
                    trade.get("deal_count", 2),
                    json.dumps(trade.get("raw_deals", [])),
                    1 if trade.get("is_demo") else 0,
                    now,
                    trade["position_id"],
                ),
            )
            return int(existing["id"])

        cur = conn.execute(
            """
            INSERT INTO trades (
                position_id, symbol, direction, volume, entry_price, exit_price,
                open_time, close_time, duration_seconds, assigned_date, session,
                gross_profit, commission, swap, fee, net_profit,
                risk_amount, rr_ratio, notes, tags, deal_count, raw_deals_json,
                is_demo, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trade["position_id"],
                trade["symbol"],
                trade["direction"],
                trade["volume"],
                trade["entry_price"],
                trade["exit_price"],
                trade["open_time"],
                trade["close_time"],
                trade["duration_seconds"],
                trade["assigned_date"],
                trade["session"],
                trade["gross_profit"],
                trade["commission"],
                trade["swap"],
                trade["fee"],
                trade["net_profit"],
                trade.get("risk_amount"),
                trade.get("rr_ratio"),
                trade.get("notes", ""),
                json.dumps(trade.get("tags", []), ensure_ascii=False),
                trade.get("deal_count", 2),
                json.dumps(trade.get("raw_deals", [])),
                1 if trade.get("is_demo") else 0,
                now,
                now,
            ),
        )
        return int(cur.lastrowid)


def list_trades(
    db_path: Path | str | None = None,
    date_str: str | None = None,
    month_prefix: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch closed trades ordered chronologically by close_time."""
    query = "SELECT * FROM trades"
    params: list[Any] = []
    if date_str:
        query += " WHERE assigned_date = ?"
        params.append(date_str)
    elif month_prefix:
        query += " WHERE assigned_date LIKE ?"
        params.append(f"{month_prefix}%")
    query += " ORDER BY close_time ASC, id ASC"

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
        return [_deserialize_trade(r) for r in rows]


def get_trade(trade_id: int, db_path: Path | str | None = None) -> dict[str, Any] | None:
    """Fetch a single trade by primary id."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
        return _deserialize_trade(row) if row else None


def update_trade_journal(
    trade_id: int,
    notes: str | None = None,
    tags: list[str] | None = None,
    risk_amount: float | None = ...,
    rr_ratio: float | None = ...,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Update notes, tags, risk_amount, or rr_ratio for an existing trade."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
        if not row:
            return None

        new_notes = row["notes"] if notes is None else notes
        new_tags = row["tags"] if tags is None else json.dumps(tags, ensure_ascii=False)
        new_risk = row["risk_amount"] if risk_amount is ... else risk_amount
        new_rr = row["rr_ratio"] if rr_ratio is ... else rr_ratio
        now = utc_now_iso()

        conn.execute(
            """
            UPDATE trades SET notes = ?, tags = ?, risk_amount = ?, rr_ratio = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_notes, new_tags, new_risk, new_rr, now, trade_id),
        )
    return get_trade(trade_id, db_path)


def get_daily_note(date_str: str, db_path: Path | str | None = None) -> dict[str, Any]:
    """Fetch daily note and tags for a given YYYY-MM-DD date."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM daily_notes WHERE date = ?", (date_str,)
        ).fetchone()
        if not row:
            return {"date": date_str, "note": "", "tags": [], "updated_at": None}
        try:
            tags = json.loads(row["tags"] or "[]")
        except json.JSONDecodeError:
            tags = []
        return {
            "date": row["date"],
            "note": row["note"],
            "tags": tags,
            "updated_at": row["updated_at"],
        }


def upsert_daily_note(
    date_str: str,
    note: str,
    tags: list[str],
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Create or update daily note and tags."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO daily_notes (date, note, tags, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                note = excluded.note,
                tags = excluded.tags,
                updated_at = excluded.updated_at
            """,
            (date_str, note, json.dumps(tags, ensure_ascii=False), now),
        )
    return get_daily_note(date_str, db_path)


def list_daily_notes_for_month(
    month_prefix: str, db_path: Path | str | None = None
) -> dict[str, dict[str, Any]]:
    """Return a date-keyed dict of daily notes for YYYY-MM."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM daily_notes WHERE date LIKE ?", (f"{month_prefix}%",)
        ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                tags = json.loads(row["tags"] or "[]")
            except json.JSONDecodeError:
                tags = []
            out[row["date"]] = {
                "date": row["date"],
                "note": row["note"],
                "tags": tags,
                "updated_at": row["updated_at"],
            }
        return out


def add_screenshot(
    file_path: str,
    original_name: str,
    trade_id: int | None = None,
    date_str: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Record a saved screenshot file path in SQLite."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO screenshots (trade_id, date, file_path, original_name, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (trade_id, date_str, file_path, original_name, now),
        )
        sid = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM screenshots WHERE id = ?", (sid,)).fetchone()
        return dict(row)


def list_screenshots(
    trade_id: int | None = None,
    date_str: str | None = None,
    month_prefix: str | None = None,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """List screenshots filtered by trade_id, date, or month prefix."""
    with get_connection(db_path) as conn:
        if trade_id is not None:
            rows = conn.execute(
                "SELECT * FROM screenshots WHERE trade_id = ? ORDER BY id DESC",
                (trade_id,),
            ).fetchall()
        elif date_str is not None:
            rows = conn.execute(
                """
                SELECT s.* FROM screenshots s
                LEFT JOIN trades t ON s.trade_id = t.id
                WHERE s.date = ? OR t.assigned_date = ?
                ORDER BY s.id DESC
                """,
                (date_str, date_str),
            ).fetchall()
        elif month_prefix is not None:
            rows = conn.execute(
                """
                SELECT s.* FROM screenshots s
                LEFT JOIN trades t ON s.trade_id = t.id
                WHERE s.date LIKE ? OR t.assigned_date LIKE ?
                ORDER BY s.id DESC
                """,
                (f"{month_prefix}%", f"{month_prefix}%"),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM screenshots ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]


def delete_screenshot(screenshot_id: int, db_path: Path | str | None = None) -> dict[str, Any] | None:
    """Delete screenshot record and return deleted row metadata."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM screenshots WHERE id = ?", (screenshot_id,)
        ).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM screenshots WHERE id = ?", (screenshot_id,))
        return dict(row)


def list_reminders(db_path: Path | str | None = None) -> list[dict[str, Any]]:
    """Return all configured scheduled reminders."""
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM reminders ORDER BY id ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["enabled"] = bool(d["enabled"])
            d["send_telegram"] = bool(d["send_telegram"])
            d["send_desktop"] = bool(d["send_desktop"])
            d["is_default"] = bool(d["is_default"])
            out.append(d)
        return out


def get_reminder(reminder_id: int, db_path: Path | str | None = None) -> dict[str, Any] | None:
    """Return a single reminder by id."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["enabled"] = bool(d["enabled"])
        d["send_telegram"] = bool(d["send_telegram"])
        d["send_desktop"] = bool(d["send_desktop"])
        d["is_default"] = bool(d["is_default"])
        return d


def create_reminder(data: dict[str, Any], db_path: Path | str | None = None) -> dict[str, Any]:
    """Insert a new scheduled reminder."""
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO reminders (
                name, message, cron_days, hour, minute, timezone,
                enabled, send_telegram, send_desktop, is_default
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                data["name"],
                data["message"],
                data.get("cron_days", "mon-fri"),
                int(data["hour"]),
                int(data["minute"]),
                data.get("timezone", "America/New_York"),
                1 if data.get("enabled", True) else 0,
                1 if data.get("send_telegram", True) else 0,
                1 if data.get("send_desktop", True) else 0,
            ),
        )
        rid = int(cur.lastrowid)
    return get_reminder(rid, db_path)  # type: ignore[return-value]


def update_reminder(
    reminder_id: int, data: dict[str, Any], db_path: Path | str | None = None
) -> dict[str, Any] | None:
    """Update fields of an existing reminder."""
    existing = get_reminder(reminder_id, db_path)
    if not existing:
        return None
    merged = {**existing, **data}
    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE reminders SET
                name = ?, message = ?, cron_days = ?, hour = ?, minute = ?,
                timezone = ?, enabled = ?, send_telegram = ?, send_desktop = ?
            WHERE id = ?
            """,
            (
                merged["name"],
                merged["message"],
                merged["cron_days"],
                int(merged["hour"]),
                int(merged["minute"]),
                merged["timezone"],
                1 if merged["enabled"] else 0,
                1 if merged["send_telegram"] else 0,
                1 if merged["send_desktop"] else 0,
                reminder_id,
            ),
        )
    return get_reminder(reminder_id, db_path)


def mark_reminder_triggered(reminder_id: int, db_path: Path | str | None = None) -> None:
    """Record last trigger timestamp for a reminder."""
    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE reminders SET last_triggered_at = ? WHERE id = ?",
            (utc_now_iso(), reminder_id),
        )


def delete_reminder(reminder_id: int, db_path: Path | str | None = None) -> bool:
    """Delete a reminder by id."""
    with get_connection(db_path) as conn:
        cur = conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        return cur.rowcount > 0


def has_alert_been_sent(alert_key: str, db_path: Path | str | None = None) -> bool:
    """Check if an alert key has already been sent."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM alert_log WHERE alert_key = ?", (alert_key,)
        ).fetchone()
        return row is not None


def record_alert_sent(
    alert_key: str, alert_type: str, message: str, db_path: Path | str | None = None
) -> None:
    """Persist sent alert key to prevent duplicate notifications."""
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO alert_log (alert_key, alert_type, message, sent_at)
            VALUES (?, ?, ?, ?)
            """,
            (alert_key, alert_type, message, utc_now_iso()),
        )


def clear_demo_data(db_path: Path | str | None = None) -> dict[str, int]:
    """Remove all seeded demo trades and associated demo daily notes/alerts."""
    with get_connection(db_path) as conn:
        demo_dates_rows = conn.execute(
            "SELECT DISTINCT assigned_date FROM trades WHERE is_demo = 1"
        ).fetchall()
        demo_dates = [r["assigned_date"] for r in demo_dates_rows]

        cur = conn.execute("DELETE FROM trades WHERE is_demo = 1")
        deleted_trades = cur.rowcount

        # Remove daily notes only for dates that no longer have real trades
        deleted_notes = 0
        for d in demo_dates:
            remaining = conn.execute(
                "SELECT 1 FROM trades WHERE assigned_date = ? LIMIT 1", (d,)
            ).fetchone()
            if not remaining:
                c2 = conn.execute("DELETE FROM daily_notes WHERE date = ?", (d,))
                deleted_notes += c2.rowcount

        conn.execute("DELETE FROM alert_log WHERE alert_key LIKE 'demo:%'")
        return {"deleted_trades": deleted_trades, "deleted_notes": deleted_notes}


def _deserialize_signal(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["triggers"] = json.loads(d.get("triggers") or "[]")
    except json.JSONDecodeError:
        d["triggers"] = []
    mss_val = d.get("mss_confirmed")
    d["mss_confirmed"] = None if mss_val is None else bool(mss_val)
    return d


def create_ai_signal(signal: dict[str, Any], db_path: Path | str | None = None) -> dict[str, Any]:
    """Insert a new PENDING AI signal into ai_signals."""
    created_at = signal.get("created_at") or utc_now_iso()
    sweep_level = signal.get("sweep_level")
    disp_ratio = signal.get("displacement_ratio")
    mss_confirmed = signal.get("mss_confirmed")
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO ai_signals (
                created_at, symbol, direction, entry, sl, tp, risk_usd, lot,
                score, triggers, trigger_label, session,
                sweep_level, sweep_type, displacement_ratio, mss_confirmed,
                news_context,
                status, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            (
                created_at,
                signal["symbol"],
                signal["direction"],
                float(signal["entry"]),
                float(signal["sl"]),
                float(signal["tp"]),
                float(signal["risk_usd"]),
                float(signal["lot"]),
                int(signal["score"]),
                json.dumps(signal.get("triggers", []), ensure_ascii=False),
                signal.get("trigger_label", ""),
                signal.get("session", ""),
                float(sweep_level) if sweep_level is not None else None,
                signal.get("sweep_type"),
                float(disp_ratio) if disp_ratio is not None else None,
                None if mss_confirmed is None else int(bool(mss_confirmed)),
                signal.get("news_context"),
                signal.get("notes", ""),
            ),
        )
        sid = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM ai_signals WHERE id = ?", (sid,)).fetchone()
        return _deserialize_signal(row)


def get_ai_signal(signal_id: int, db_path: Path | str | None = None) -> dict[str, Any] | None:
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM ai_signals WHERE id = ?", (signal_id,)).fetchone()
        return _deserialize_signal(row) if row else None


def _deserialize_shadow(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    mss_val = d.get("mss_confirmed")
    d["mss_confirmed"] = None if mss_val is None else bool(mss_val)
    return d


def create_shadow_signal(shadow: dict[str, Any], db_path: Path | str | None = None) -> dict[str, Any]:
    """Insert a new SHADOW_PENDING blocked candidate into shadow_signals."""
    ts_utc = shadow.get("timestamp_utc") or utc_now_iso()
    disp_ratio = shadow.get("displacement_ratio")
    mss_confirmed = shadow.get("mss_confirmed")
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO shadow_signals (
                timestamp_utc, source, direction, block_reason,
                entry_price, sl_price, tp_price,
                displacement_ratio, mss_confirmed, news_context, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'SHADOW_PENDING')
            """,
            (
                ts_utc,
                shadow.get("source", "MT5"),
                shadow["direction"],
                shadow["block_reason"],
                float(shadow["entry_price"]),
                float(shadow["sl_price"]),
                float(shadow["tp_price"]),
                float(disp_ratio) if disp_ratio is not None else None,
                None if mss_confirmed is None else int(bool(mss_confirmed)),
                shadow.get("news_context"),
            ),
        )
        sid = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM shadow_signals WHERE id = ?", (sid,)).fetchone()
        return _deserialize_shadow(row)


def list_shadow_signals(limit: int = 500, db_path: Path | str | None = None) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM shadow_signals ORDER BY timestamp_utc DESC, id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [_deserialize_shadow(r) for r in rows]


def list_pending_shadow_signals(db_path: Path | str | None = None) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM shadow_signals WHERE status = 'SHADOW_PENDING' ORDER BY timestamp_utc ASC, id ASC"
        ).fetchall()
        return [_deserialize_shadow(r) for r in rows]


def has_recent_shadow_signal(
    direction: str,
    block_reason: str,
    now_utc: datetime,
    window_minutes: int = 15,
    db_path: Path | str | None = None,
) -> bool:
    """Return True if a shadow signal with same direction + block_reason exists within `window_minutes`."""
    cutoff = (now_utc - timedelta(minutes=max(1, window_minutes))).astimezone(timezone.utc)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT timestamp_utc FROM shadow_signals
            WHERE direction = ? AND block_reason = ?
            ORDER BY timestamp_utc DESC, id DESC LIMIT 10
            """,
            (direction, block_reason),
        ).fetchall()
    for row in rows:
        try:
            ts = datetime.fromisoformat(row["timestamp_utc"]).astimezone(timezone.utc)
            if ts >= cutoff:
                return True
        except ValueError:
            continue
    return False


def resolve_shadow_signal(
    shadow_id: int,
    status: str,
    exit_price: float,
    resolved_at_utc: str,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Resolve a SHADOW_PENDING record as SHADOW_TP_HIT or SHADOW_SL_HIT."""
    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE shadow_signals
            SET status = ?, exit_price = ?, resolved_at_utc = ?
            WHERE id = ? AND status = 'SHADOW_PENDING'
            """,
            (status, float(exit_price), resolved_at_utc, shadow_id),
        )
        row = conn.execute("SELECT * FROM shadow_signals WHERE id = ?", (shadow_id,)).fetchone()
        return _deserialize_shadow(row) if row else None


def list_ai_signals(limit: int = 200, db_path: Path | str | None = None) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM ai_signals ORDER BY created_at DESC, id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [_deserialize_signal(r) for r in rows]


def list_pending_ai_signals(db_path: Path | str | None = None) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM ai_signals WHERE status = 'PENDING' ORDER BY created_at ASC, id ASC"
        ).fetchall()
        return [_deserialize_signal(r) for r in rows]


def resolve_ai_signal(
    signal_id: int,
    status: str,
    resolved_at: str,
    close_price: float | None,
    pnl_r: float,
    pnl_usd: float,
    duration_minutes: int,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Resolve a PENDING signal as TP_HIT, SL_HIT, or EXPIRED."""
    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE ai_signals SET
                status = ?, resolved_at = ?, close_price = ?,
                pnl_r = ?, pnl_usd = ?, duration_minutes = ?
            WHERE id = ? AND status = 'PENDING'
            """,
            (status, resolved_at, close_price, float(pnl_r), float(pnl_usd), int(duration_minutes), signal_id),
        )
    return get_ai_signal(signal_id, db_path=db_path)
