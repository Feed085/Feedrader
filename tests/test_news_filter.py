from __future__ import annotations

import urllib.error
from datetime import datetime, timezone

from backend import news_filter, signal_engine


def _sample_events() -> list[dict]:
    return [
        # High-Impact USD event: 2026-12-22 08:30 EST = 13:30 UTC = 16:30 Istanbul
        {
            "title": "CPI m/m",
            "country": "USD",
            "date": "2026-12-22T08:30:00-05:00",
            "impact": "High",
        },
        # Low impact USD -> must be ignored
        {
            "title": "Minor Bond Auction",
            "country": "USD",
            "date": "2026-12-22T10:00:00-05:00",
            "impact": "Low",
        },
        # Non-USD High -> must be ignored
        {
            "title": "ECB Rate Decision",
            "country": "EUR",
            "date": "2026-12-22T08:30:00-05:00",
            "impact": "High",
        },
    ]


def test_news_blackout_blocks_within_30_minutes():
    events = _sample_events()
    # 13:15 UTC -> 15 min before CPI (13:30 UTC) -> BLACKOUT!
    res_before = news_filter.check_usd_news(
        now_utc=datetime(2026, 12, 22, 13, 15, tzinfo=timezone.utc),
        window_minutes=30,
        tz_name="Europe/Istanbul",
        events=events,
    )
    assert res_before["news_blackout"] is True
    assert res_before["blocking_event"]["title"] == "CPI m/m"

    # 13:55 UTC -> 25 min after CPI -> BLACKOUT!
    res_after = news_filter.check_usd_news(
        now_utc=datetime(2026, 12, 22, 13, 55, tzinfo=timezone.utc),
        window_minutes=30,
        tz_name="Europe/Istanbul",
        events=events,
    )
    assert res_after["news_blackout"] is True

    # Ensure signal_engine suppresses signal during blackout
    analysis = {
        "symbol": "XAUUSD",
        "price": 2642.5,
        "trend_h1": "BULLISH",
        "trend_m15": "BULLISH",
        "atr_m5": 2.0,
        "sweep_m15": {"direction": "BUY", "swept_level": 2639.0, "sweep_extreme": 2638.5},
        "fvg_touch": {"BUY": {"direction": "BUY", "low": 2640.5, "high": 2643.0}, "SELL": None},
        "session": {"name": "New York (08:30 Penceresi)", "active": True},
    }
    assert signal_engine.build_signal_candidate(analysis, {"signal_min_score": 80}, news_status=res_before) is None


def test_same_day_news_note_outside_blackout_window():
    events = _sample_events()
    # 09:00 UTC (12:00 Istanbul) -> 4.5 hours before CPI -> no blackout, same-day note!
    res = news_filter.check_usd_news(
        now_utc=datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc),
        window_minutes=30,
        tz_name="Europe/Istanbul",
        events=events,
    )
    assert res["news_blackout"] is False
    assert res["same_day_note"] is not None
    assert "16:30" in res["same_day_note"]
    assert "CPI m/m" in res["same_day_note"]
    assert "USD High" in res["same_day_note"]

    analysis = {
        "symbol": "XAUUSD",
        "price": 2642.5,
        "trend_h1": "BULLISH",
        "trend_m15": "BULLISH",
        "atr_m5": 2.0,
        "sweep_m15": {"direction": "BUY", "swept_level": 2639.0, "sweep_level": 2639.0, "sweep_type": "M15_SWING_LOW", "sweep_extreme": 2638.5},
        "fvg_touch": {"BUY": {"direction": "BUY", "low": 2640.5, "high": 2643.0}, "SELL": None},
        "displacement_by_dir": {"BUY": {"displacement": True, "direction": "BUY", "ratio": 1.8}, "SELL": {"displacement": False, "ratio": 0.6}},
        "mss_by_dir": {"BUY": {"mss_confirmed": True, "timeframe": "M5", "level": 2641.5}, "SELL": {"mss_confirmed": False}},
        "session": {"name": "London", "active": True},
    }
    cand = signal_engine.build_signal_candidate(analysis, {"signal_min_score": 80}, news_status=res)
    assert cand is not None
    assert cand["news_note"] == res["same_day_note"]


def test_network_error_fails_open(monkeypatch):
    def boom(*args, **kwargs):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(news_filter, "fetch_calendar_events", boom)
    res = news_filter.check_usd_news(now_utc=datetime(2026, 12, 22, 13, 20, tzinfo=timezone.utc))
    assert res["news_blackout"] is False
    assert res["today_events"] == []
    assert res["error"] is not None
