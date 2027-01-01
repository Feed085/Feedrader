from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfoNotFoundError

from backend import database, news_calendar, notifier, shadow_tracker, signal_engine, signal_tracker, stop_autopsy, xauusd_analyzer
from scripts import cloud_xauusd_bot


def _valid_analysis(price: float = 3600.0, disp_ratio: float = 1.9, direction: str = "BUY") -> dict:
    other = "SELL" if direction == "BUY" else "BUY"
    trend = "BULLISH" if direction == "BUY" else "BEARISH"
    sweep_type = "M15_SWING_LOW" if direction == "BUY" else "M15_SWING_HIGH"
    sweep_level = price - 3.0 if direction == "BUY" else price + 3.0
    sweep_extreme = price - 3.5 if direction == "BUY" else price + 3.5
    fvg_zone = (
        {"direction": "BUY", "low": price - 2.0, "high": price + 0.5}
        if direction == "BUY"
        else {"direction": "SELL", "low": price - 0.5, "high": price + 2.0}
    )
    return {
        "symbol": "XAUUSD",
        "price": price,
        "trend_h4": trend,
        "trend_h1": trend,
        "trend_m15": trend,
        "atr_m5": 2.0,
        "sweeps_by_dir": {
            direction: {
                "direction": direction,
                "sweep_level": sweep_level,
                "sweep_type": sweep_type,
                "sweep_extreme": sweep_extreme,
                "label": "M15 Likidite Alımı",
            },
            other: None,
        },
        "fvg_touch": {direction: fvg_zone, other: None},
        "displacement_by_dir": {
            direction: {"displacement": True, "direction": direction, "ratio": disp_ratio},
            other: {"displacement": False, "direction": other, "ratio": 0.4},
        },
        "mss_by_dir": {
            direction: {"mss_confirmed": True, "timeframe": "M5", "level": price - 0.5},
            other: {"mss_confirmed": False},
        },
        "session": {"name": "London", "active": True},
    }


def _dummy_bundle(now_utc: datetime) -> dict:
    candle = {
        "time": now_utc.isoformat(),
        "open": 3600.0,
        "high": 3601.0,
        "low": 3599.0,
        "close": 3600.0,
        "tick_volume": 100,
    }
    return {"M5": [candle], "M15": [candle], "H1": [candle]}


def _ok_news() -> dict:
    return {"news_window_blocked": False, "news_blackout": False, "news_status": "ok", "news_context": None}


def test_excessive_displacement_boundary_and_block():
    settings = {**database.DEFAULT_SETTINGS, "signal_min_score": 80}
    london_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)  # 13:00 IST

    # Exactly 2.5 -> allowed
    cand, reason = signal_engine.evaluate_signal_candidate(
        _valid_analysis(disp_ratio=2.5),
        settings,
        now_utc=london_utc,
        news_status=_ok_news(),
    )
    assert cand is not None
    assert reason is None
    assert cand["displacement_ratio"] == 2.5

    # > 2.5 -> blocked with BLOCKED_EXCESSIVE_DISPLACEMENT
    cand2, reason2 = signal_engine.evaluate_signal_candidate(
        _valid_analysis(disp_ratio=2.51),
        settings,
        now_utc=london_utc,
        news_status=_ok_news(),
    )
    assert cand2 is None
    assert reason2 == "BLOCKED_EXCESSIVE_DISPLACEMENT"


def test_asia_session_block_hours_and_tz_fallback(monkeypatch):
    # 01:59 IST = 22:59 UTC -> allowed
    assert signal_engine.is_blocked_asia_session(datetime(2026, 12, 29, 22, 59, tzinfo=timezone.utc)) is False
    # 02:00 IST = 23:00 UTC -> blocked
    assert signal_engine.is_blocked_asia_session(datetime(2026, 12, 29, 23, 0, tzinfo=timezone.utc)) is True
    # 09:59 IST = 06:59 UTC -> blocked
    assert signal_engine.is_blocked_asia_session(datetime(2026, 12, 30, 6, 59, tzinfo=timezone.utc)) is True
    # 10:00 IST = 07:00 UTC -> allowed
    assert signal_engine.is_blocked_asia_session(datetime(2026, 12, 30, 7, 0, tzinfo=timezone.utc)) is False

    # Fallback when tzdata / Europe/Istanbul is unavailable
    def _raise_missing(_name: str):
        raise ZoneInfoNotFoundError("no tzdata")

    monkeypatch.setattr(signal_engine, "ZoneInfo", _raise_missing)
    assert signal_engine.is_blocked_asia_session(datetime(2026, 12, 29, 23, 0, tzinfo=timezone.utc)) is True
    assert signal_engine.is_blocked_asia_session(datetime(2026, 12, 30, 7, 0, tzinfo=timezone.utc)) is False


def test_local_signal_cycle_blocks_and_records_shadow_signals(tmp_path, monkeypatch):
    db_path = tmp_path / "local.db"
    shadow_csv = tmp_path / "shadow.csv"
    database.init_db(db_path)
    monkeypatch.setenv("FEEDRADER_SHADOW_CSV_PATH", str(shadow_csv))

    notifications: list[str] = []
    monkeypatch.setattr(
        notifier,
        "dispatch_notification",
        lambda title, message, **kwargs: notifications.append(f"{title} {message}"),
    )
    monkeypatch.setattr(news_calendar, "check_news_calendar", lambda **kwargs: _ok_news())

    # 1. Excessive displacement during London (13:00 IST) -> no real trade, no notify, shadow saved
    london_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(xauusd_analyzer, "fetch_mt5_bundle", lambda sym: _dummy_bundle(london_utc))
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: _valid_analysis(price=3600.0, disp_ratio=3.4, direction="BUY"),
    )
    res_disp = signal_tracker.run_signal_cycle(db_path=db_path, force=True, now_utc=london_utc)
    assert res_disp["new_signal"] is None
    assert res_disp["block_reason"] == "BLOCKED_EXCESSIVE_DISPLACEMENT"
    assert database.list_ai_signals(db_path=db_path) == []
    assert notifications == []

    # 2. Asia session (03:00 IST = 00:00 UTC) -> no real trade, no notify, shadow saved
    asia_utc = datetime(2026, 12, 30, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(xauusd_analyzer, "fetch_mt5_bundle", lambda sym: _dummy_bundle(asia_utc))
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: _valid_analysis(price=3605.0, disp_ratio=1.9, direction="SELL"),
    )
    res_asia = signal_tracker.run_signal_cycle(db_path=db_path, force=True, now_utc=asia_utc)
    assert res_asia["new_signal"] is None
    assert res_asia["block_reason"] == "BLOCKED_ASIA_SESSION"
    assert database.list_ai_signals(db_path=db_path) == []
    assert notifications == []

    rows = database.list_shadow_signals(db_path=db_path)
    reasons = {r["block_reason"] for r in rows}
    assert "BLOCKED_EXCESSIVE_DISPLACEMENT" in reasons
    assert "BLOCKED_ASIA_SESSION" in reasons
    assert shadow_csv.exists()

    # Resolve shadows: excessive displacement -> SL_HIT (saved), asia -> TP_HIT (missed)
    by_reason_row = {r["block_reason"]: r for r in rows}
    database.resolve_shadow_signal(
        by_reason_row["BLOCKED_EXCESSIVE_DISPLACEMENT"]["id"],
        status="SHADOW_SL_HIT",
        exit_price=by_reason_row["BLOCKED_EXCESSIVE_DISPLACEMENT"]["sl_price"],
        resolved_at_utc=london_utc.isoformat(),
        db_path=db_path,
    )
    database.resolve_shadow_signal(
        by_reason_row["BLOCKED_ASIA_SESSION"]["id"],
        status="SHADOW_TP_HIT",
        exit_price=by_reason_row["BLOCKED_ASIA_SESSION"]["tp_price"],
        resolved_at_utc=asia_utc.isoformat(),
        db_path=db_path,
    )

    # shadow_tracker summary includes both new block_reasons in saved_rate
    sh_summary = shadow_tracker.compute_shadow_summary(db_path=db_path)
    assert sh_summary["total"] == 2
    assert sh_summary["sl_hit"] == 1
    assert sh_summary["tp_hit"] == 1
    assert sh_summary["saved_rate"] == 50.0
    assert {b["block_reason"] for b in sh_summary["by_reason"]} == {
        "BLOCKED_EXCESSIVE_DISPLACEMENT",
        "BLOCKED_ASIA_SESSION",
    }

    # stop_autopsy summary also includes both automatically
    autopsy = stop_autopsy.run_stop_autopsy(
        cloud_json_path=tmp_path / "missing.json",
        db_path=db_path,
        csv_path=tmp_path / "missing.csv",
    )
    assert autopsy["shadow_summary"]["total"] == 2
    assert autopsy["shadow_summary"]["saved_rate"] == 50.0
    assert {b["block_reason"] for b in autopsy["shadow_summary"]["by_reason"]} == {
        "BLOCKED_EXCESSIVE_DISPLACEMENT",
        "BLOCKED_ASIA_SESSION",
    }


def test_cloud_cycle_blocks_excessive_displacement_and_asia_session(tmp_path, monkeypatch):
    json_path = tmp_path / "cloud.json"
    csv_path = tmp_path / "cloud.csv"
    sent: list[str] = []

    monkeypatch.setattr(news_calendar, "check_news_calendar", lambda **kwargs: _ok_news())

    # 1. Excessive displacement in London (13:00 IST)
    london_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: _valid_analysis(price=3600.0, disp_ratio=3.1, direction="BUY"),
    )
    res_disp = cloud_xauusd_bot.run_cloud_cycle(
        bundle=_dummy_bundle(london_utc),
        json_path=json_path,
        csv_path=csv_path,
        now_utc=london_utc,
        notify_fn=sent.append,
        force_market_open=True,
    )
    assert res_disp["new_signal"] is None
    assert res_disp["block_reason"] == "BLOCKED_EXCESSIVE_DISPLACEMENT"
    assert res_disp["changed"] is False
    assert sent == []

    # 2. Asia session (05:00 IST = 02:00 UTC)
    asia_utc = datetime(2026, 12, 30, 2, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: _valid_analysis(price=3600.0, disp_ratio=1.8, direction="BUY"),
    )
    res_asia = cloud_xauusd_bot.run_cloud_cycle(
        bundle=_dummy_bundle(asia_utc),
        json_path=json_path,
        csv_path=csv_path,
        now_utc=asia_utc,
        notify_fn=sent.append,
        force_market_open=True,
    )
    assert res_asia["new_signal"] is None
    assert res_asia["block_reason"] == "BLOCKED_ASIA_SESSION"
    assert res_asia["changed"] is False
    assert sent == []
