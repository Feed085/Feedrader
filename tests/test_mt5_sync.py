from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from backend.mt5_sync import (
    DEAL_ENTRY_IN,
    DEAL_ENTRY_OUT,
    DEAL_TYPE_BUY,
    DEAL_TYPE_SELL,
    aggregate_position_deals,
    classify_session,
    compute_assigned_date,
)


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_assigned_date_midnight_split_next_day():
    # Istanbul (UTC+3): Opens 22:00 local (19:00 UTC) Dec 10, Closes 04:00 local (01:00 UTC) Dec 11
    # Dec 10 duration = 2h, Dec 11 duration = 4h -> assigned to Dec 11
    tz = ZoneInfo("Europe/Istanbul")
    open_dt = datetime(2026, 12, 10, 22, 0, tzinfo=tz).astimezone(timezone.utc)
    close_dt = datetime(2026, 12, 11, 4, 0, tzinfo=tz).astimezone(timezone.utc)
    assert compute_assigned_date(open_dt, close_dt, "Europe/Istanbul") == "2026-12-11"


def test_assigned_date_midnight_split_same_day():
    # Opens 20:00 local Dec 10, Closes 01:00 local Dec 11 -> 4h on Dec 10 vs 1h on Dec 11 -> Dec 10
    tz = ZoneInfo("Europe/Istanbul")
    open_dt = datetime(2026, 12, 10, 20, 0, tzinfo=tz).astimezone(timezone.utc)
    close_dt = datetime(2026, 12, 11, 1, 0, tzinfo=tz).astimezone(timezone.utc)
    assert compute_assigned_date(open_dt, close_dt, "Europe/Istanbul") == "2026-12-10"


def test_assigned_date_multi_day_swing():
    # Opens Dec 10 21:00 (3h), stays all Dec 11 (24h), closes Dec 12 10:00 (10h) -> Dec 11
    tz = ZoneInfo("Europe/Istanbul")
    open_dt = datetime(2026, 12, 10, 21, 0, tzinfo=tz).astimezone(timezone.utc)
    close_dt = datetime(2026, 12, 12, 10, 0, tzinfo=tz).astimezone(timezone.utc)
    assert compute_assigned_date(open_dt, close_dt, "Europe/Istanbul") == "2026-12-11"


def test_aggregate_filters_balance_merges_partial_closes_and_excludes_open():
    deals = [
        # Non-trade BALANCE deal -> must be ignored
        {
            "ticket": 1,
            "position_id": 0,
            "type": 2,  # DEAL_TYPE_BALANCE
            "entry": DEAL_ENTRY_IN,
            "symbol": "",
            "volume": 0.0,
            "price": 0.0,
            "profit": 5000.0,
            "commission": 0.0,
            "swap": 0.0,
            "fee": 0.0,
            "time": _utc(2026, 12, 1, 8, 0).timestamp(),
        },
        # Position 101: BUY 0.20 XAUUSD, closed in 2 partial closes (0.10 + 0.10)
        {
            "ticket": 10,
            "position_id": 101,
            "type": DEAL_TYPE_BUY,
            "entry": DEAL_ENTRY_IN,
            "symbol": "XAUUSD",
            "volume": 0.20,
            "price": 2600.0,
            "profit": 0.0,
            "commission": -2.0,
            "swap": 0.0,
            "fee": -0.5,
            "time": _utc(2026, 12, 10, 14, 0).timestamp(),
        },
        {
            "ticket": 11,
            "position_id": 101,
            "type": DEAL_TYPE_SELL,
            "entry": DEAL_ENTRY_OUT,
            "symbol": "XAUUSD",
            "volume": 0.10,
            "price": 2605.0,
            "profit": 50.0,
            "commission": -1.0,
            "swap": 0.0,
            "fee": 0.0,
            "time": _utc(2026, 12, 10, 14, 30).timestamp(),
        },
        {
            "ticket": 12,
            "position_id": 101,
            "type": DEAL_TYPE_SELL,
            "entry": DEAL_ENTRY_OUT,
            "symbol": "XAUUSD",
            "volume": 0.10,
            "price": 2610.0,
            "profit": 100.0,
            "commission": -1.0,
            "swap": -1.5,
            "fee": 0.0,
            "time": _utc(2026, 12, 10, 15, 0).timestamp(),
        },
        # Position 102: Still partially open (0.20 IN, 0.10 OUT) -> must be excluded
        {
            "ticket": 20,
            "position_id": 102,
            "type": DEAL_TYPE_SELL,
            "entry": DEAL_ENTRY_IN,
            "symbol": "EURUSD",
            "volume": 0.20,
            "price": 1.0500,
            "profit": 0.0,
            "commission": -1.0,
            "swap": 0.0,
            "fee": 0.0,
            "time": _utc(2026, 12, 10, 16, 0).timestamp(),
        },
        {
            "ticket": 21,
            "position_id": 102,
            "type": DEAL_TYPE_BUY,
            "entry": DEAL_ENTRY_OUT,
            "symbol": "EURUSD",
            "volume": 0.10,
            "price": 1.0490,
            "profit": 10.0,
            "commission": -0.5,
            "swap": 0.0,
            "fee": 0.0,
            "time": _utc(2026, 12, 10, 16, 30).timestamp(),
        },
    ]

    trades = aggregate_position_deals(deals, tz_name="Europe/Istanbul")
    assert len(trades) == 1
    t = trades[0]
    assert t["position_id"] == 101
    assert t["direction"] == "BUY"
    assert t["volume"] == 0.20
    assert t["entry_price"] == 2600.0
    assert t["exit_price"] == 2607.5  # weighted average of 2605 and 2610
    assert t["gross_profit"] == 150.0
    assert t["commission"] == -4.0
    assert t["swap"] == -1.5
    assert t["fee"] == -0.5
    assert t["net_profit"] == 144.0  # 150 - 4 - 1.5 - 0.5
    assert t["deal_count"] == 3
    assert t["session"] == "New York"


def test_session_classification():
    assert classify_session(_utc(2026, 12, 10, 3, 0)) == "Asia"
    assert classify_session(_utc(2026, 12, 10, 9, 30)) == "London"
    assert classify_session(_utc(2026, 12, 10, 14, 0)) == "New York"
