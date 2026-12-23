from __future__ import annotations

import csv
import json
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from backend import database, news_calendar, signal_engine, signal_tracker, xauusd_analyzer
from scripts import cloud_xauusd_bot


def _sample_events() -> list[dict]:
    return [
        # Tracked USD High: 2026-12-23 08:30 EST = 13:30 UTC = 16:30 IST
        {"title": "Core PCE", "country": "USD", "date": "2026-12-23T08:30:00-05:00", "impact": "High"},
        # Tracked USD High later same day: 10:00 EST = 15:00 UTC = 18:00 IST
        {"title": "GDP", "country": "USD", "date": "2026-12-23T10:00:00-05:00", "impact": "High"},
        # Non-tracked USD High -> must be ignored
        {"title": "ISM Manufacturing Prices", "country": "USD", "date": "2026-12-23T08:30:00-05:00", "impact": "High"},
        # Non-USD High -> must be ignored
        {"title": "ECB Rate Decision", "country": "EUR", "date": "2026-12-23T08:30:00-05:00", "impact": "High"},
        # USD Medium -> must be ignored
        {"title": "CPI m/m", "country": "USD", "date": "2026-12-23T08:30:00-05:00", "impact": "Medium"},
    ]


def _valid_analysis() -> dict:
    return {
        "symbol": "XAUUSD",
        "price": 3600.0,
        "trend_h4": "BULLISH",
        "trend_h1": "BULLISH",
        "trend_m15": "BULLISH",
        "atr_m5": 2.0,
        "sweeps_by_dir": {
            "BUY": {
                "direction": "BUY",
                "sweep_level": 3598.2,
                "sweep_type": "ASIAN_LOW",
                "sweep_extreme": 3596.8,
                "label": "Asian Low Sweep",
                "is_key_level": True,
            },
            "SELL": None,
        },
        "fvg_touch": {"BUY": {"direction": "BUY", "low": 3598.5, "high": 3601.0}, "SELL": None},
        "displacement_by_dir": {
            "BUY": {"displacement": True, "direction": "BUY", "ratio": 1.8},
            "SELL": {"displacement": False, "ratio": 0.4},
        },
        "mss_by_dir": {
            "BUY": {"mss_confirmed": True, "timeframe": "M5", "level": 3599.5},
            "SELL": {"mss_confirmed": False},
        },
        "session": {"name": "New York (08:30 Penceresi)", "active": True, "is_ny_830": True},
    }


def test_keyword_filtering_and_utc_window_blocking():
    events = _sample_events()
    settings = {**database.DEFAULT_SETTINGS, "signal_min_score": 80}

    # 13:20 UTC -> 10 min before Core PCE (13:30 UTC) -> BLOCKED_NEWS_WINDOW
    res_before = news_calendar.check_news_calendar(
        now_utc=datetime(2026, 12, 23, 13, 20, tzinfo=timezone.utc),
        events=events,
    )
    assert res_before["news_status"] == "ok"
    assert res_before["news_window_blocked"] is True
    assert res_before["news_blackout"] is False  # No collision with BLOCKED_NEWS
    assert res_before["blocking_event"]["title"] == "Core PCE"

    cand, reason = signal_engine.evaluate_signal_candidate(_valid_analysis(), settings, news_status=res_before)
    assert cand is None
    assert reason == "BLOCKED_NEWS_WINDOW"

    # 13:45 UTC -> exactly +15 min after Core PCE -> still BLOCKED_NEWS_WINDOW
    res_after = news_calendar.check_news_calendar(
        now_utc=datetime(2026, 12, 23, 13, 45, tzinfo=timezone.utc),
        events=events,
    )
    assert res_after["news_window_blocked"] is True

    # 13:14 UTC -> 16 min before Core PCE -> ALLOWED with upcoming IST context
    res_open_before = news_calendar.check_news_calendar(
        now_utc=datetime(2026, 12, 23, 13, 14, tzinfo=timezone.utc),
        events=events,
        tz_name="Europe/Istanbul",
    )
    assert res_open_before["news_window_blocked"] is False
    assert res_open_before["news_context"] == "Core PCE (16:30 IST)"

    # 13:46 UTC -> 16 min after Core PCE -> ALLOWED with recent context
    res_open_after = news_calendar.check_news_calendar(
        now_utc=datetime(2026, 12, 23, 13, 46, tzinfo=timezone.utc),
        events=events,
    )
    assert res_open_after["news_window_blocked"] is False
    assert res_open_after["news_context"] == "Core PCE (16dk önce)"

    # 15:30 UTC -> 2h after Core PCE (13:30 UTC) and 30m after GDP (15:00 UTC) -> most recent wins
    res_2h = news_calendar.check_news_calendar(
        now_utc=datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc),
        events=[events[0]],  # Only Core PCE
    )
    assert res_2h["news_window_blocked"] is False
    assert res_2h["news_context"] == "Core PCE (2sa önce)"

    cand_ok, reason_ok = signal_engine.evaluate_signal_candidate(_valid_analysis(), settings, news_status=res_2h)
    assert reason_ok is None
    assert cand_ok is not None
    assert cand_ok["news_context"] == "Core PCE (2sa önce)"


def test_telegram_news_context_line_under_structure_line():
    settings = {**database.DEFAULT_SETTINGS, "signal_min_score": 80}
    recent_sig = {
        "symbol": "XAU/USD",
        "source": "twelvedata",
        "direction": "BUY",
        "score": 95,
        "trigger_label": "Asian Low Sweep + M5 Bullish FVG + Displacement + MSS",
        "sweep_level": 3598.2,
        "displacement_ratio": 1.8,
        "mss_confirmed": True,
        "news_context": "Core PCE (2sa önce)",
        "entry": 3600.0,
        "sl": 3596.3,
        "tp": 3607.4,
        "lot": 1.35,
        "risk_usd": 500.0,
    }
    cloud_msg = cloud_xauusd_bot.format_new_signal_text(recent_sig, settings)
    lines = cloud_msg.splitlines()
    struct_idx = next(i for i, l in enumerate(lines) if l.startswith("📐 Yapı:"))
    assert lines[struct_idx + 1] == "📰 Haber: Core PCE (2sa önce)"

    upcoming_sig = {**recent_sig, "news_context": "GDP (16:30 IST)"}
    _, local_body = signal_tracker.format_new_signal_message(upcoming_sig, settings)
    local_lines = local_body.splitlines()
    s_idx = next(i for i, l in enumerate(local_lines) if l.startswith("📐 Yapı:"))
    assert local_lines[s_idx + 1] == "📰 Yaklaşan: GDP (16:30 IST)"


def test_calendar_6h_cache_and_expiry(tmp_path, monkeypatch):
    news_calendar.clear_cache()
    cache_file = tmp_path / "ff_cache.json"
    calls = {"count": 0}
    sample = _sample_events()

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(sample).encode("utf-8")

    def fake_urlopen(req, timeout=10):
        calls["count"] += 1
        return _FakeResp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    t0 = datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc)

    # First call hits network and writes disk cache
    d1 = news_calendar.fetch_calendar_events(cache_path=cache_file, ttl_hours=6, now_utc=t0)
    assert len(d1) == len(sample)
    assert calls["count"] == 1
    assert cache_file.exists()

    # Second call 2h later hits memory cache
    news_calendar.fetch_calendar_events(cache_path=cache_file, ttl_hours=6, now_utc=t0 + timedelta(hours=2))
    assert calls["count"] == 1

    # Clearing memory cache still hits disk cache at +3h
    news_calendar.clear_cache()
    news_calendar.fetch_calendar_events(cache_path=cache_file, ttl_hours=6, now_utc=t0 + timedelta(hours=3))
    assert calls["count"] == 1

    # Past 6h TTL triggers fresh network fetch
    news_calendar.fetch_calendar_events(cache_path=cache_file, ttl_hours=6, now_utc=t0 + timedelta(hours=6, minutes=1))
    assert calls["count"] == 2
    news_calendar.clear_cache()


def test_api_failure_returns_unavailable_and_allows_bot(monkeypatch):
    news_calendar.clear_cache()

    def boom(*args, **kwargs):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(news_calendar, "fetch_calendar_events", boom)
    res = news_calendar.check_news_calendar(now_utc=datetime(2026, 12, 23, 13, 30, tzinfo=timezone.utc))
    assert res["news_status"] == "unavailable"
    assert res["news_window_blocked"] is False
    assert res["news_blackout"] is False
    assert res["news_context"] is None
    assert res["error"] is not None

    cand, reason = signal_engine.evaluate_signal_candidate(
        _valid_analysis(),
        {**database.DEFAULT_SETTINGS, "signal_min_score": 80},
        news_status=res,
    )
    assert reason is None
    assert cand is not None
    assert cand["news_context"] is None


def test_cloud_bot_news_window_block_and_journal_news_context(tmp_path, monkeypatch):
    t_blocked = datetime(2026, 12, 23, 13, 25, tzinfo=timezone.utc)
    t_ok = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)  # 30m after Core PCE (13:30 UTC), GDP at 15:00 UTC
    m5 = [
        {"time": (t_ok - timedelta(minutes=5)).isoformat(), "open": 3599.0, "high": 3601.0, "low": 3598.0, "close": 3600.0, "tick_volume": 100}
    ]
    bundle = {"M5": m5, "M15": m5, "H1": m5}
    monkeypatch.setattr(xauusd_analyzer, "analyze_structure", lambda *a, **kw: _valid_analysis())
    monkeypatch.setattr(news_calendar, "fetch_calendar_events", lambda **kw: _sample_events())

    # 1. Inside ±15 min -> BLOCKED_NEWS_WINDOW
    r_block = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle,
        json_path=tmp_path / "b.json",
        csv_path=tmp_path / "b.csv",
        now_utc=t_blocked,
        notify_fn=lambda _: None,
    )
    assert r_block["new_signal"] is None
    assert r_block["block_reason"] == "BLOCKED_NEWS_WINDOW"
    assert r_block["news_status"] == "ok"

    # 2. Outside ±15 min -> emits signal with news_context persisted in JSON & CSV
    msgs: list[str] = []
    json_path = tmp_path / "ok.json"
    csv_path = tmp_path / "ok.csv"
    r_ok = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle,
        json_path=json_path,
        csv_path=csv_path,
        now_utc=t_ok,
        notify_fn=msgs.append,
    )
    assert r_ok["new_signal"] is not None
    assert r_ok["new_signal"]["news_context"] == "Core PCE (30dk önce)"
    assert any("📰 Haber: Core PCE (30dk önce)" in m for m in msgs)

    saved = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved[0]["news_context"] == "Core PCE (30dk önce)"
    with csv_path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["news_context"] == "Core PCE (30dk önce)"


def test_sqlite_migration_adds_nullable_news_context(tmp_path):
    db_path = tmp_path / "pre_news.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE ai_signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            symbol TEXT NOT NULL,
            direction TEXT NOT NULL,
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
            status TEXT NOT NULL DEFAULT 'PENDING',
            resolved_at TEXT,
            close_price REAL,
            pnl_r REAL,
            pnl_usd REAL,
            duration_minutes INTEGER,
            notes TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        INSERT INTO ai_signals (created_at, symbol, direction, entry, sl, tp, risk_usd, lot, score, status)
        VALUES ('2026-12-22T10:00:00+00:00', 'XAUUSD', 'BUY', 3590.0, 3585.0, 3600.0, 500.0, 1.0, 88, 'TP_HIT')
        """
    )
    conn.commit()
    conn.close()

    database.init_db(db_path)
    rows = database.list_ai_signals(db_path=db_path)
    assert len(rows) == 1
    assert rows[0]["news_context"] is None

    created = database.create_ai_signal(
        {
            "created_at": "2026-12-23T14:00:00+00:00",
            "symbol": "XAUUSD",
            "direction": "BUY",
            "entry": 3600.0,
            "sl": 3596.0,
            "tp": 3608.0,
            "risk_usd": 500.0,
            "lot": 1.25,
            "score": 95,
            "news_context": "GDP (16:30 IST)",
        },
        db_path=db_path,
    )
    assert created["news_context"] == "GDP (16:30 IST)"
