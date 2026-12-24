from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

try:
    import MetaTrader5 as mt5  # type: ignore
except ImportError:
    mt5 = None  # type: ignore

from backend import database

DEAL_TYPE_BUY = 0
DEAL_TYPE_SELL = 1

DEAL_ENTRY_IN = 0
DEAL_ENTRY_OUT = 1
DEAL_ENTRY_INOUT = 2
DEAL_ENTRY_OUT_BY = 3


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _to_utc_datetime(value: Any) -> datetime:
    """Normalize epoch seconds, epoch ms, ISO string, or datetime to UTC-aware datetime."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, (int, float)):
        # Handle milliseconds if value looks like ms epoch
        if value > 1e12:
            value = value / 1000.0
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if isinstance(value, str):
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    raise ValueError(f"Unsupported timestamp value: {value!r}")


def compute_assigned_date(
    open_dt: datetime,
    close_dt: datetime,
    tz_name: str = "Europe/Istanbul",
) -> str:
    """
    Split a trade across midnight (00:00) boundaries in the configured timezone
    and return the calendar date (YYYY-MM-DD) where the position remained open longest.
    """
    tz = ZoneInfo(tz_name)
    open_local = _to_utc_datetime(open_dt).astimezone(tz)
    close_local = _to_utc_datetime(close_dt).astimezone(tz)

    if close_local <= open_local:
        return close_local.date().isoformat()

    best_date = open_local.date()
    best_duration = timedelta(0)

    cursor_date = open_local.date()
    end_date = close_local.date()
    while cursor_date <= end_date:
        day_start = datetime.combine(cursor_date, time.min, tzinfo=tz)
        day_end = day_start + timedelta(days=1)
        overlap_start = max(open_local, day_start)
        overlap_end = min(close_local, day_end)
        overlap = max(timedelta(0), overlap_end - overlap_start)
        if overlap >= best_duration:
            best_duration = overlap
            best_date = cursor_date
        cursor_date += timedelta(days=1)

    return best_date.isoformat()


def classify_session(open_dt: datetime) -> str:
    """Classify trading session based on UTC open hour."""
    dt_utc = _to_utc_datetime(open_dt)
    hour = dt_utc.hour
    if 8 <= hour < 13:
        return "London"
    if 13 <= hour < 22:
        return "New York"
    return "Asia"


def aggregate_position_deals(
    deals: Iterable[Any],
    tz_name: str = "Europe/Istanbul",
    open_position_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    """
    Group MT5 deals by position_id, filter out non-buy/sell deals and still-open positions,
    merge partial closes into single closed trade records, and compute net profit & assigned_date.
    """
    grouped: dict[int, list[Any]] = defaultdict(list)

    for deal in deals:
        deal_type = _field(deal, "type")
        if deal_type not in (DEAL_TYPE_BUY, DEAL_TYPE_SELL):
            continue
        pos_id = int(_field(deal, "position_id", 0) or 0)
        if pos_id <= 0:
            continue
        grouped[pos_id].append(deal)

    closed_trades: list[dict[str, Any]] = []
    open_ids = open_position_ids or set()

    for pos_id, pos_deals in grouped.items():
        if pos_id in open_ids:
            continue

        # Sort deals chronologically
        pos_deals.sort(key=lambda d: (_to_utc_datetime(_field(d, "time_msc") or _field(d, "time")), int(_field(d, "ticket", 0) or 0)))

        in_deals = [
            d for d in pos_deals if _field(d, "entry") in (DEAL_ENTRY_IN, DEAL_ENTRY_INOUT)
        ]
        out_deals = [
            d
            for d in pos_deals
            if _field(d, "entry") in (DEAL_ENTRY_OUT, DEAL_ENTRY_OUT_BY, DEAL_ENTRY_INOUT)
        ]

        if not in_deals or not out_deals:
            continue

        in_vol = sum(float(_field(d, "volume", 0.0) or 0.0) for d in in_deals)
        out_vol = sum(float(_field(d, "volume", 0.0) or 0.0) for d in out_deals)
        if in_vol <= 0 or abs(in_vol - out_vol) > 1e-5:
            # Position is still open or partially open (no floating PnL tracked)
            continue

        first_in = in_deals[0]
        direction = "BUY" if _field(first_in, "type") == DEAL_TYPE_BUY else "SELL"
        symbol = str(_field(first_in, "symbol", "")).strip()

        entry_price = (
            sum(float(_field(d, "price", 0.0)) * float(_field(d, "volume", 0.0)) for d in in_deals)
            / in_vol
        )
        exit_price = (
            sum(float(_field(d, "price", 0.0)) * float(_field(d, "volume", 0.0)) for d in out_deals)
            / out_vol
        )

        open_dt = _to_utc_datetime(_field(in_deals[0], "time_msc") or _field(in_deals[0], "time"))
        close_dt = _to_utc_datetime(_field(out_deals[-1], "time_msc") or _field(out_deals[-1], "time"))
        duration_seconds = max(0, int((close_dt - open_dt).total_seconds()))

        gross_profit = sum(float(_field(d, "profit", 0.0) or 0.0) for d in pos_deals)
        commission = sum(float(_field(d, "commission", 0.0) or 0.0) for d in pos_deals)
        swap = sum(float(_field(d, "swap", 0.0) or 0.0) for d in pos_deals)
        fee = sum(float(_field(d, "fee", 0.0) or 0.0) for d in pos_deals)
        net_profit = round(gross_profit + commission + swap + fee, 2)

        raw_deals = [
            {
                "ticket": int(_field(d, "ticket", 0) or 0),
                "entry": int(_field(d, "entry", 0) or 0),
                "type": int(_field(d, "type", 0) or 0),
                "volume": float(_field(d, "volume", 0.0) or 0.0),
                "price": float(_field(d, "price", 0.0) or 0.0),
                "profit": float(_field(d, "profit", 0.0) or 0.0),
                "commission": float(_field(d, "commission", 0.0) or 0.0),
                "swap": float(_field(d, "swap", 0.0) or 0.0),
                "fee": float(_field(d, "fee", 0.0) or 0.0),
                "time": _to_utc_datetime(_field(d, "time_msc") or _field(d, "time")).isoformat(),
            }
            for d in pos_deals
        ]

        closed_trades.append(
            {
                "position_id": pos_id,
                "symbol": symbol,
                "direction": direction,
                "volume": round(in_vol, 4),
                "entry_price": round(entry_price, 6),
                "exit_price": round(exit_price, 6),
                "open_time": open_dt.isoformat(),
                "close_time": close_dt.isoformat(),
                "duration_seconds": duration_seconds,
                "assigned_date": compute_assigned_date(open_dt, close_dt, tz_name),
                "session": classify_session(open_dt),
                "gross_profit": round(gross_profit, 2),
                "commission": round(commission, 2),
                "swap": round(swap, 2),
                "fee": round(fee, 2),
                "net_profit": net_profit,
                "deal_count": len(pos_deals),
                "raw_deals": raw_deals,
                "is_demo": False,
            }
        )

    closed_trades.sort(key=lambda t: t["close_time"])
    return closed_trades


def _initialize_mt5() -> tuple[bool, str]:
    """Initialize connection to the local MetaTrader 5 terminal."""
    if mt5 is None:
        return False, "MetaTrader5 Python kütüphanesi kurulu değil."

    init_kwargs: dict[str, Any] = {}
    mt5_path = os.getenv("MT5_PATH", "").strip()
    mt5_login = os.getenv("MT5_LOGIN", "").strip()
    mt5_password = os.getenv("MT5_PASSWORD", "").strip()
    mt5_server = os.getenv("MT5_SERVER", "").strip()

    if mt5_path:
        init_kwargs["path"] = mt5_path
    if mt5_login and mt5_password and mt5_server:
        try:
            init_kwargs["login"] = int(mt5_login)
            init_kwargs["password"] = mt5_password
            init_kwargs["server"] = mt5_server
        except ValueError:
            return False, "MT5_LOGIN geçerli bir sayı değil."

    ok = mt5.initialize(**init_kwargs) if init_kwargs else mt5.initialize()
    if not ok:
        err = mt5.last_error()
        return False, f"MT5 terminale bağlanılamadı: {err}"
    return True, "Bağlı"


def get_mt5_status() -> dict[str, Any]:
    """Probe whether MetaTrader 5 terminal is reachable without modifying DB."""
    if mt5 is None:
        return {
            "library_installed": False,
            "connected": False,
            "message": "MetaTrader5 kütüphanesi bulunamadı.",
            "account": None,
        }

    ok, msg = _initialize_mt5()
    if not ok:
        return {
            "library_installed": True,
            "connected": False,
            "message": msg,
            "account": None,
        }

    try:
        info = mt5.account_info()
        account_data = None
        if info is not None:
            account_data = {
                "login": info.login,
                "server": info.server,
                "balance": info.balance,
                "currency": info.currency,
                "company": info.company,
            }
        return {
            "library_installed": True,
            "connected": True,
            "message": "MT5 bağlantısı aktif",
            "account": account_data,
        }
    finally:
        mt5.shutdown()


def sync_mt5_trades(
    db_path: Path | str | None = None,
    full_resync: bool = False,
) -> dict[str, Any]:
    """
    Connect to MT5, fetch closed deals after last_sync_time, fetch complete deal history
    for each touched position_id (to capture earlier entry deals & partial closes),
    and upsert closed trades into SQLite.
    """
    settings = database.get_settings(db_path)
    tz_name = settings.get("timezone", "Europe/Istanbul")

    if mt5 is None:
        return {
            "ok": False,
            "connected": False,
            "synced_count": 0,
            "new_trade_ids": [],
            "message": "MetaTrader5 kütüphanesi kurulu değil.",
        }

    ok, msg = _initialize_mt5()
    if not ok:
        return {
            "ok": False,
            "connected": False,
            "synced_count": 0,
            "new_trade_ids": [],
            "message": msg,
        }

    try:
        now_utc = datetime.now(timezone.utc)
        last_sync_raw = None if full_resync else settings.get("last_sync_time")
        if last_sync_raw:
            # Wide lookback/lookahead handles broker UTC offsets (e.g. UTC+3) & multi-day closes
            from_dt = _to_utc_datetime(last_sync_raw) - timedelta(hours=6)
        else:
            from_dt = now_utc - timedelta(days=365)

        to_dt = now_utc + timedelta(hours=14)
        recent_deals = mt5.history_deals_get(from_dt, to_dt)
        if recent_deals is None:
            err = mt5.last_error()
            return {
                "ok": False,
                "connected": True,
                "synced_count": 0,
                "new_trade_ids": [],
                "message": f"MT5 işlem geçmişi alınamadı: {err}",
            }

        touched_position_ids: set[int] = set()
        for d in recent_deals:
            if _field(d, "type") in (DEAL_TYPE_BUY, DEAL_TYPE_SELL):
                pid = int(_field(d, "position_id", 0) or 0)
                if pid > 0:
                    touched_position_ids.add(pid)

        # Fetch complete deal history for each touched position_id so entries opened
        # before last_sync_time are included.
        all_deals: list[Any] = []
        for pid in sorted(touched_position_ids):
            pos_deals = mt5.history_deals_get(position=pid)
            if pos_deals:
                all_deals.extend(pos_deals)

        open_positions = mt5.positions_get() or []
        open_pos_ids = {int(_field(p, "ticket", 0) or 0) for p in open_positions}

        closed_trades = aggregate_position_deals(
            all_deals, tz_name=tz_name, open_position_ids=open_pos_ids
        )

        existing_positions = {
            t["position_id"] for t in database.list_trades(db_path=db_path)
        }
        new_trade_ids: list[int] = []
        for trade in closed_trades:
            tid = database.upsert_trade(trade, db_path=db_path)
            if trade["position_id"] not in existing_positions:
                new_trade_ids.append(tid)

        database.update_settings({"last_sync_time": now_utc.isoformat()}, db_path=db_path)
        return {
            "ok": True,
            "connected": True,
            "synced_count": len(closed_trades),
            "new_count": len(new_trade_ids),
            "new_trade_ids": new_trade_ids,
            "last_sync_time": now_utc.isoformat(),
            "message": f"Senkronizasyon tamamlandı ({len(closed_trades)} pozisyon işlendi, {len(new_trade_ids)} yeni).",
        }
    finally:
        mt5.shutdown()
