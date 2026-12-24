from __future__ import annotations

import csv
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend import database, signal_engine

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SHADOW_CSV_PATH = BASE_DIR / "data" / "shadow_signals.csv"

SHADOW_FIELDS = [
    "id",
    "timestamp_utc",
    "source",
    "direction",
    "block_reason",
    "entry_price",
    "sl_price",
    "tp_price",
    "displacement_ratio",
    "mss_confirmed",
    "news_context",
    "status",
    "exit_price",
    "resolved_at_utc",
]


def get_shadow_csv_path() -> Path:
    custom = os.getenv("FEEDRADER_SHADOW_CSV_PATH", "").strip()
    path = Path(custom) if custom else DEFAULT_SHADOW_CSV_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def export_shadow_csv(
    db_path: Path | str | None = None,
    csv_path: Path | None = None,
) -> Path:
    """Persist all shadow_signals rows to data/shadow_signals.csv."""
    target = csv_path or get_shadow_csv_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = database.list_shadow_signals(limit=5000, db_path=db_path)
    rows.reverse()  # chronological

    with target.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=SHADOW_FIELDS)
        writer.writeheader()
        for s in rows:
            writer.writerow(
                {
                    "id": s["id"],
                    "timestamp_utc": s["timestamp_utc"],
                    "source": s["source"],
                    "direction": s["direction"],
                    "block_reason": s["block_reason"],
                    "entry_price": s["entry_price"],
                    "sl_price": s["sl_price"],
                    "tp_price": s["tp_price"],
                    "displacement_ratio": s.get("displacement_ratio") if s.get("displacement_ratio") is not None else "",
                    "mss_confirmed": "" if s.get("mss_confirmed") is None else ("true" if s.get("mss_confirmed") else "false"),
                    "news_context": s.get("news_context") or "",
                    "status": s["status"],
                    "exit_price": s.get("exit_price") if s.get("exit_price") is not None else "",
                    "resolved_at_utc": s.get("resolved_at_utc") or "",
                }
            )
    return target


def record_blocked_shadow_signal(
    analysis: dict[str, Any],
    settings: dict[str, Any],
    block_reason: str | None,
    source: str = "MT5",
    now_utc: datetime | None = None,
    news_status: dict[str, Any] | None = None,
    db_path: Path | str | None = None,
    csv_path: Path | None = None,
    dedup_minutes: int = 15,
) -> dict[str, Any] | None:
    """
    Silently record a blocked candidate into `shadow_signals` + `shadow_signals.csv`,
    deduplicating identical (direction, block_reason) within `dedup_minutes` (default 15 min).
    Never sends Telegram notifications.
    """
    if not block_reason or block_reason not in signal_engine.TRACKED_SHADOW_BLOCK_REASONS:
        return None

    dt_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cand = signal_engine.build_blocked_shadow_candidate(
        analysis,
        settings,
        block_reason=block_reason,
        now_utc=dt_utc,
        news_status=news_status,
    )
    if not cand:
        return None

    if database.has_recent_shadow_signal(
        cand["direction"],
        cand["block_reason"],
        dt_utc,
        window_minutes=dedup_minutes,
        db_path=db_path,
    ):
        return None

    cand["source"] = source
    saved = database.create_shadow_signal(cand, db_path=db_path)
    export_shadow_csv(db_path=db_path, csv_path=csv_path)
    return saved


def evaluate_shadow_resolution(
    shadow: dict[str, Any],
    candles: list[dict[str, Any]],
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    """
    Evaluate strictly post-creation candles to check if a SHADOW_PENDING signal hit TP or SL.
    Uses conservative SL-first ordering on same-candle touches.
    """
    created_dt = datetime.fromisoformat(shadow["timestamp_utc"]).astimezone(timezone.utc)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)

    sl = float(shadow["sl_price"])
    tp = float(shadow["tp_price"])
    direction = shadow["direction"]

    for c in candles:
        c_dt = datetime.fromisoformat(c["time"]).astimezone(timezone.utc)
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

        if hit_sl:
            return {
                "status": "SHADOW_SL_HIT",
                "exit_price": sl,
                "resolved_at_utc": c_dt.isoformat(),
            }
        if hit_tp:
            return {
                "status": "SHADOW_TP_HIT",
                "exit_price": tp,
                "resolved_at_utc": c_dt.isoformat(),
            }

    return None


def resolve_pending_shadow_signals(
    candles_m5: list[dict[str, Any]],
    db_path: Path | str | None = None,
    csv_path: Path | None = None,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Silently resolve all SHADOW_PENDING signals without sending Telegram messages."""
    pending = database.list_pending_shadow_signals(db_path=db_path)
    resolved: list[dict[str, Any]] = []
    for item in pending:
        outcome = evaluate_shadow_resolution(item, candles_m5, now_utc=now_utc)
        if not outcome:
            continue
        updated = database.resolve_shadow_signal(
            item["id"],
            status=outcome["status"],
            exit_price=outcome["exit_price"],
            resolved_at_utc=outcome["resolved_at_utc"],
            db_path=db_path,
        )
        if updated:
            resolved.append(updated)

    if resolved:
        export_shadow_csv(db_path=db_path, csv_path=csv_path)
    return resolved


def compute_shadow_summary(db_path: Path | str | None = None) -> dict[str, Any]:
    """
    Summarize per-block_reason outcomes:
    - `sl_hit` = SHADOW_SL_HIT (kurtarılan kayıp / saved losses)
    - `tp_hit` = SHADOW_TP_HIT (kaçan fırsat / missed opportunities)
    """
    rows = database.list_shadow_signals(limit=5000, db_path=db_path)
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        buckets[r["block_reason"]].append(r)

    by_reason: list[dict[str, Any]] = []
    for reason in sorted(buckets.keys()):
        items = buckets[reason]
        tp_hit = sum(1 for x in items if x["status"] == "SHADOW_TP_HIT")
        sl_hit = sum(1 for x in items if x["status"] == "SHADOW_SL_HIT")
        pending = sum(1 for x in items if x["status"] == "SHADOW_PENDING")
        denom = tp_hit + sl_hit
        by_reason.append(
            {
                "block_reason": reason,
                "total": len(items),
                "pending": pending,
                "sl_hit": sl_hit,
                "tp_hit": tp_hit,
                "saved_rate": round((sl_hit / denom) * 100.0, 1) if denom > 0 else 0.0,
            }
        )

    total_tp = sum(b["tp_hit"] for b in by_reason)
    total_sl = sum(b["sl_hit"] for b in by_reason)
    total_pending = sum(b["pending"] for b in by_reason)
    total_denom = total_tp + total_sl

    return {
        "total": len(rows),
        "pending": total_pending,
        "sl_hit": total_sl,
        "tp_hit": total_tp,
        "saved_rate": round((total_sl / total_denom) * 100.0, 1) if total_denom > 0 else 0.0,
        "by_reason": by_reason,
    }
