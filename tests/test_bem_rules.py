from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from backend import bem_rules, database, notifier


def _trade(
    tid: int,
    assigned_date: str,
    close_time: str,
    net_profit: float,
    symbol: str = "XAUUSD",
    session: str = "New York",
    tags: list[str] | None = None,
    risk_amount: float | None = None,
) -> dict:
    return {
        "id": tid,
        "position_id": 1000 + tid,
        "symbol": symbol,
        "direction": "BUY",
        "volume": 0.1,
        "entry_price": 2600.0,
        "exit_price": 2610.0,
        "open_time": close_time,
        "close_time": close_time,
        "duration_seconds": 1800,
        "assigned_date": assigned_date,
        "session": session,
        "gross_profit": net_profit,
        "commission": 0.0,
        "swap": 0.0,
        "fee": 0.0,
        "net_profit": net_profit,
        "risk_amount": risk_amount,
        "rr_ratio": 1.5,
        "notes": "",
        "tags": tags or [],
        "deal_count": 2,
        "is_demo": False,
    }


def test_bem_rules_consistency_trailing_dd_and_streaks():
    settings = {
        **database.DEFAULT_SETTINGS,
        "starting_balance": 5000.0,
        "profit_target": 450.0,
        "daily_loss_personal": -70.0,
        "daily_loss_bem": -150.0,
        "weekly_loss_limit": -150.0,
        "max_trailing_dd_personal": -150.0,
        "max_trailing_dd_bem": -300.0,
        "single_trade_risk_limit": 60.0,
    }
    tz = ZoneInfo("Europe/Istanbul")
    ref_dt = datetime(2026, 12, 18, 15, 0, tzinfo=tz)

    trades = [
        # Day 14: +200 (creates HWM = 5200)
        _trade(1, "2026-12-14", "2026-12-14T15:00:00+00:00", 200.0),
        # Day 18 (today): 4 consecutive losses totaling -160 -> daily_bem breached, weekly breached,
        # trailing dd = -160 (personal alarm -150 breached), streak = 4 breached!
        # Also trade 2 has -65 loss (> $60 single risk limit)!
        _trade(2, "2026-12-18", "2026-12-18T10:00:00+00:00", -65.0),
        _trade(3, "2026-12-18", "2026-12-18T11:00:00+00:00", -35.0),
        _trade(4, "2026-12-18", "2026-12-18T12:00:00+00:00", -30.0),
        _trade(5, "2026-12-18", "2026-12-18T13:00:00+00:00", -30.0),
    ]

    status = bem_rules.compute_bem_status(trades, settings, reference_dt=ref_dt)
    assert status["current_balance"] == 5040.0
    assert status["high_water_mark"] == 5200.0
    assert status["current_trailing_dd"] == -160.0
    assert status["trailing_dd_personal_breached"] is True
    assert status["trailing_dd_bem_breached"] is False
    assert status["daily_pnl"] == -160.0
    assert status["daily_personal_breached"] is True
    assert status["daily_bem_breached"] is True
    assert status["weekly_pnl"] == 40.0  # +200 on Mon 14th - 160 on Fri 18th = +40
    assert status["weekly_limit_breached"] is False
    assert status["current_losing_streak"] == 4
    assert status["consecutive_loss_breached"] is True
    assert status["risk_violation_count"] == 1
    assert status["risk_violation_trade_ids"] == [2]

    # Best day = 200, total net profit = 40 -> 200 / 40 = 500% -> > 35%!
    # Required min total profit = 200 / 0.35 = 571.43
    assert status["consistency_violated"] is True
    assert status["best_day_profit"] == 200.0
    assert status["required_min_total_profit"] == 571.43
    assert status["additional_profit_needed"] == 531.43


def test_alert_deduplication_prevents_spam(tmp_path, monkeypatch):
    db_path = tmp_path / "test_alerts.db"
    database.init_db(db_path)

    sent_calls = []
    monkeypatch.setattr(
        notifier,
        "dispatch_notification",
        lambda **kwargs: sent_calls.append(kwargs) or {"ok": True},
    )

    tz = ZoneInfo("Europe/Istanbul")
    today_str = datetime.now(tz).date().isoformat()
    # Insert 4 consecutive losses today totaling -$3,200 with one -$1,300 trade (> $1,200 limit)
    for idx, pnl in enumerate([-1300.0, -700.0, -600.0, -600.0], start=1):
        database.upsert_trade(
            {
                "position_id": 5000 + idx,
                "symbol": "XAUUSD",
                "direction": "BUY",
                "volume": 0.1,
                "entry_price": 2600.0,
                "exit_price": 2595.0,
                "open_time": f"{today_str}T10:0{idx}:00+00:00",
                "close_time": f"{today_str}T10:1{idx}:00+00:00",
                "duration_seconds": 600,
                "assigned_date": today_str,
                "session": "London",
                "gross_profit": pnl,
                "commission": 0.0,
                "swap": 0.0,
                "fee": 0.0,
                "net_profit": pnl,
                "deal_count": 2,
                "raw_deals": [],
                "is_demo": False,
            },
            db_path=db_path,
        )

    first_run = notifier.evaluate_and_notify_alerts(db_path=db_path)
    assert len(first_run) >= 5  # daily_personal, daily_bem, weekly_limit, consec_loss, trade_risk, trailing_dd_personal
    first_count = len(sent_calls)

    # Second run with no new breaches must send 0 alerts!
    second_run = notifier.evaluate_and_notify_alerts(db_path=db_path)
    assert second_run == []
    assert len(sent_calls) == first_count


def test_per_trade_summary_notification_for_new_trade(tmp_path, monkeypatch):
    db_path = tmp_path / "test_summary.db"
    database.init_db(db_path)

    sent_calls = []
    monkeypatch.setattr(
        notifier,
        "dispatch_notification",
        lambda **kwargs: sent_calls.append(kwargs) or {"ok": True},
    )

    tz = ZoneInfo("Europe/Istanbul")
    today_str = datetime.now(tz).date().isoformat()
    tid = database.upsert_trade(
        {
            "position_id": 6001,
            "symbol": "XAUUSD",
            "direction": "BUY",
            "volume": 0.1,
            "entry_price": 2600.0,
            "exit_price": 2603.5,
            "open_time": f"{today_str}T10:00:00+00:00",
            "close_time": f"{today_str}T10:15:00+00:00",
            "duration_seconds": 900,
            "assigned_date": today_str,
            "session": "London",
            "gross_profit": 35.0,
            "commission": 0.0,
            "swap": 0.0,
            "fee": 0.0,
            "net_profit": 35.0,
            "deal_count": 2,
            "raw_deals": [],
            "is_demo": False,
        },
        db_path=db_path,
    )

    first = notifier.evaluate_and_notify_alerts(db_path=db_path, new_trade_ids=[tid])
    assert len(first) == 1
    assert first[0]["alert_type"] == "trade_summary"
    assert "+$35.00" in first[0]["message"]
    assert len(sent_calls) == 1

    # Calling again with same trade id must not duplicate
    second = notifier.evaluate_and_notify_alerts(db_path=db_path, new_trade_ids=[tid])
    assert second == []
    assert len(sent_calls) == 1
