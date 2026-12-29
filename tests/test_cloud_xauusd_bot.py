from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta, timezone

from backend import signal_engine, xauusd_analyzer
from scripts import cloud_xauusd_bot


def _make_candles(specs: list[tuple[float, float, float, float]], start: datetime, step_min: int = 5) -> list[dict]:
    return [
        {
            "time": (start + timedelta(minutes=i * step_min)).isoformat(),
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(c),
            "tick_volume": 100,
        }
        for i, (o, h, l, c) in enumerate(specs)
    ]


def test_cloud_bot_resolves_tp_sl_expired_and_emits_new_signal(tmp_path, monkeypatch):
    json_path = tmp_path / "cloud_signal_journal.json"
    csv_path = tmp_path / "cloud_signal_journal.csv"

    t0 = datetime(2026, 12, 22, 13, 30, tzinfo=timezone.utc)  # NY 08:30 EST (Tuesday)
    seed_signals = [
        {
            "id": 1,
            "created_at": t0.isoformat(),
            "symbol": "XAUUSD (GC=F)",
            "direction": "BUY",
            "entry": 2642.50,
            "sl": 2638.00,
            "tp": 2651.50,
            "risk_usd": 500.0,
            "lot": 1.11,
            "score": 90,
            "triggers": ["trend", "sweep", "fvg", "session"],
            "trigger_label": "M15 Likidite Alımı + M5 Bullish FVG",
            "session": "New York (08:30 Penceresi)",
            "status": "PENDING",
            "resolved_at": None,
            "close_price": None,
            "pnl_r": None,
            "pnl_usd": None,
            "duration_minutes": None,
        },
        {
            "id": 2,
            "created_at": t0.isoformat(),
            "symbol": "XAUUSD (GC=F)",
            "direction": "SELL",
            "entry": 2642.50,
            "sl": 2647.00,
            "tp": 2633.50,
            "risk_usd": 500.0,
            "lot": 1.11,
            "score": 85,
            "triggers": ["trend", "fvg"],
            "trigger_label": "M5 Bearish FVG",
            "session": "London",
            "status": "PENDING",
            "resolved_at": None,
            "close_price": None,
            "pnl_r": None,
            "pnl_usd": None,
            "duration_minutes": None,
        },
        {
            "id": 3,
            "created_at": (t0 - timedelta(hours=26)).isoformat(),
            "symbol": "XAUUSD (GC=F)",
            "direction": "BUY",
            "entry": 2642.50,
            "sl": 2630.00,
            "tp": 2667.50,
            "risk_usd": 500.0,
            "lot": 0.40,
            "score": 80,
            "triggers": ["fvg"],
            "trigger_label": "M5 Bullish FVG",
            "session": "Asia",
            "status": "PENDING",
            "resolved_at": None,
            "close_price": None,
            "pnl_r": None,
            "pnl_usd": None,
            "duration_minutes": None,
        },
    ]
    cloud_xauusd_bot.save_journal(seed_signals, json_path=json_path, csv_path=csv_path)

    # Synthetic candles hitting signal 1 TP (2651.5) and signal 2 SL (2647.0)
    m5 = _make_candles(
        [
            (2642.5, 2644.0, 2641.5, 2643.5),
            (2643.5, 2652.0, 2643.0, 2651.0),
        ],
        start=t0,
        step_min=15,
    )
    bundle = {"M5": m5, "M15": m5, "H1": m5}

    # Mock analyzer + engine to verify new signal notification includes GC=F disclaimer
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: {
            "symbol": "XAUUSD",
            "price": 2655.0,
            "trend_h1": "BULLISH",
            "trend_m15": "BULLISH",
            "atr_m5": 2.0,
            "sweep_m15": {"direction": "BUY", "swept_level": 2650.0, "sweep_level": 2650.0, "sweep_type": "M15_SWING_LOW", "sweep_extreme": 2649.5},
            "sweep_m5": None,
            "fvg_touch": {"BUY": {"direction": "BUY", "low": 2653.0, "high": 2656.0}, "SELL": None},
            "displacement_by_dir": {"BUY": {"displacement": True, "direction": "BUY", "ratio": 1.8}, "SELL": {"displacement": False, "ratio": 0.4}},
            "mss_by_dir": {"BUY": {"mss_confirmed": True, "timeframe": "M5", "level": 2652.0}, "SELL": {"mss_confirmed": False}},
            "last_swing_low": 2649.5,
            "last_swing_high": 2660.0,
            "session": {"name": "New York (08:30 Penceresi)", "active": True, "is_ny_830": True},
        },
    )

    messages: list[str] = []
    settings = {
        "starting_balance": 100000.0,
        "single_trade_risk_limit": 1200.0,
        "signal_risk_pct": 0.5,
        "signal_min_score": 80,
        "signal_rr_ratio": 2.0,
        "signal_expiry_hours": 24,
        "signal_cooldown_min": 45,
        "signal_symbol": "GC=F",
    }

    res = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle,
        json_path=json_path,
        csv_path=csv_path,
        settings=settings,
        now_utc=t0 + timedelta(minutes=30),
        notify_fn=messages.append,
    )

    assert res["ok"] is True
    assert res["changed"] is True
    assert len(res["resolved"]) == 3
    assert res["new_signal"] is not None
    assert res["new_signal"]["status"] == "PENDING"
    assert res["new_signal"]["id"] == 4

    # Check persisted JSON & CSV
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    by_id = {s["id"]: s for s in saved}
    assert by_id[1]["status"] == "TP_HIT"
    assert by_id[2]["status"] == "SL_HIT"
    assert by_id[3]["status"] == "EXPIRED"
    assert by_id[4]["status"] == "PENDING"

    with csv_path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 4

    # Check Telegram messages
    assert any("TP_HIT (TUTTU)" in m for m in messages)
    assert any("SL_HIT (TUTMADI)" in m for m in messages)
    assert any("[GC=F]" in m for m in messages)
    assert any("📐 Yapı: Sweep 2650.0 + Disp 1.8x + MSS✓" in m for m in messages)
    assert by_id[4]["sweep_level"] == 2650.0
    assert by_id[4]["sweep_type"] == "M15_SWING_LOW"
    assert by_id[4]["displacement_ratio"] == 1.8
    assert by_id[4]["mss_confirmed"] is True
    assert by_id[1].get("sweep_level") is None
    assert rows[0]["sweep_level"] == ""
    assert rows[3]["sweep_level"] == "2650.0"
    assert rows[3]["mss_confirmed"] == "true"


def test_cloud_bot_skips_weekend():
    sat_utc = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    res = cloud_xauusd_bot.run_cloud_cycle(now_utc=sat_utc, notify_fn=lambda _: None)
    assert res["ok"] is True
    assert res["skipped"] is True


def test_cloud_bot_prefers_twelvedata_and_falls_back_to_yfinance(tmp_path, monkeypatch):
    t0 = datetime(2026, 12, 22, 13, 30, tzinfo=timezone.utc)
    m5 = _make_candles([(2642.0, 2644.0, 2641.0, 2643.0), (2643.0, 2645.0, 2642.0, 2644.0)], start=t0, step_min=5)
    sample_bundle = {"M5": m5, "M15": m5, "H1": m5}

    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: {
            "symbol": "XAUUSD",
            "price": 2644.0,
            "trend_h1": "BULLISH",
            "trend_m15": "BULLISH",
            "atr_m5": 2.0,
            "sweep_m15": {"direction": "BUY", "swept_level": 2640.0, "sweep_level": 2640.0, "sweep_type": "M15_SWING_LOW", "sweep_extreme": 2639.5},
            "fvg_touch": {"BUY": {"direction": "BUY", "low": 2642.0, "high": 2644.5}, "SELL": None},
            "displacement_by_dir": {"BUY": {"displacement": True, "direction": "BUY", "ratio": 1.9}, "SELL": {"displacement": False, "ratio": 0.4}},
            "mss_by_dir": {"BUY": {"mss_confirmed": True, "timeframe": "M5", "level": 2642.5}, "SELL": {"mss_confirmed": False}},
            "session": {"name": "New York (08:30 Penceresi)", "active": True, "is_ny_830": True},
        },
    )
    monkeypatch.setattr(
        cloud_xauusd_bot.news_calendar,
        "check_news_calendar",
        lambda **kw: {"news_status": "ok", "news_window_blocked": False, "news_blackout": False, "news_context": None, "same_day_note": None},
    )

    # 1. Primary: Twelve Data succeeds -> source == "twelvedata", no GC=F note
    called = {"yf": False}
    monkeypatch.setattr(cloud_xauusd_bot, "fetch_twelvedata_bundle", lambda sym="XAU/USD": sample_bundle)
    monkeypatch.setattr(cloud_xauusd_bot, "fetch_yfinance_bundle", lambda sym="GC=F": called.__setitem__("yf", True) or sample_bundle)

    msgs_td: list[str] = []
    res_td = cloud_xauusd_bot.run_cloud_cycle(
        json_path=tmp_path / "td.json",
        csv_path=tmp_path / "td.csv",
        now_utc=t0,
        notify_fn=msgs_td.append,
    )
    assert res_td["source"] == "twelvedata"
    assert called["yf"] is False
    assert res_td["new_signal"]["symbol"] == "XAU/USD"
    assert res_td["new_signal"]["source"] == "twelvedata"
    assert any("[Spot]" in m for m in msgs_td)
    assert not any("GC=F" in m for m in msgs_td)

    # 2. Fallback: Twelve Data returns None -> falls back to yfinance, includes GC=F note
    monkeypatch.setattr(cloud_xauusd_bot, "fetch_twelvedata_bundle", lambda sym="XAU/USD": None)
    msgs_yf: list[str] = []
    res_yf = cloud_xauusd_bot.run_cloud_cycle(
        json_path=tmp_path / "yf.json",
        csv_path=tmp_path / "yf.csv",
        now_utc=t0,
        notify_fn=msgs_yf.append,
    )
    assert res_yf["source"] == "yfinance"
    assert called["yf"] is True
    assert res_yf["new_signal"]["source"] == "yfinance"
    assert any("[GC=F]" in m for m in msgs_yf)


def test_cloud_bot_blocks_second_buy_when_pending_buy_exists(tmp_path, monkeypatch):
    t0 = datetime(2026, 12, 23, 8, 0, tzinfo=timezone.utc)
    later = t0 + timedelta(hours=2)
    json_path = tmp_path / "pending.json"
    csv_path = tmp_path / "pending.csv"

    cloud_xauusd_bot.save_journal(
        [
            {
                "id": 1,
                "created_at": t0.isoformat(),
                "symbol": "XAU/USD",
                "source": "twelvedata",
                "direction": "BUY",
                "entry": 3585.0,
                "sl": 3580.0,
                "tp": 3650.0,  # Far away so stays PENDING
                "risk_usd": 500.0,
                "lot": 1.0,
                "score": 95,
                "triggers": ["trend", "sweep", "fvg", "atr"],
                "trigger_label": "M5 Sweep",
                "session": "London",
                "status": "PENDING",
                "resolved_at": None,
                "close_price": None,
                "pnl_r": None,
                "pnl_usd": None,
                "duration_minutes": None,
            }
        ],
        json_path=json_path,
        csv_path=csv_path,
    )
    m5 = _make_candles([(3609.0, 3611.0, 3608.0, 3610.0)], start=later, step_min=5)
    bundle = {"M5": m5, "M15": m5, "H1": m5}
    monkeypatch.setattr(
        cloud_xauusd_bot.news_calendar,
        "check_news_calendar",
        lambda **kw: {"news_status": "ok", "news_window_blocked": False, "news_blackout": False, "news_context": None, "same_day_note": None},
    )

    # Attempt another BUY far away (3610 vs 3585) after 2h -> MUST be blocked
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: {
            "symbol": "XAUUSD",
            "price": 3610.0,
            "trend_h1": "BULLISH",
            "trend_m15": "BULLISH",
            "atr_m5": 2.0,
            "sweep_m15": {"direction": "BUY", "swept_level": 3606.0, "sweep_level": 3606.0, "sweep_type": "M15_SWING_LOW", "sweep_extreme": 3605.5},
            "fvg_touch": {"BUY": {"direction": "BUY", "low": 3608.0, "high": 3611.0}, "SELL": None},
            "displacement_by_dir": {"BUY": {"displacement": True, "direction": "BUY", "ratio": 1.8}, "SELL": {"displacement": False, "ratio": 0.4}},
            "mss_by_dir": {"BUY": {"mss_confirmed": True, "timeframe": "M5", "level": 3609.0}, "SELL": {"mss_confirmed": False}},
            "session": {"name": "London", "active": True},
        },
    )
    msgs: list[str] = []
    res_buy = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle, json_path=json_path, csv_path=csv_path, now_utc=later, notify_fn=msgs.append
    )
    assert res_buy["new_signal"] is None
    assert res_buy["block_reason"] == "BLOCKED_PENDING_SAME_DIR"
    assert msgs == []

    # Opposite SELL while BUY is PENDING -> ALLOWED
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: {
            "symbol": "XAUUSD",
            "price": 3610.0,
            "trend_h1": "BEARISH",
            "trend_m15": "BEARISH",
            "atr_m5": 2.0,
            "sweep_m15": {"direction": "SELL", "swept_level": 3614.0, "sweep_level": 3614.0, "sweep_type": "M15_SWING_HIGH", "sweep_extreme": 3614.5},
            "fvg_touch": {"BUY": None, "SELL": {"direction": "SELL", "low": 3609.0, "high": 3612.0}},
            "displacement_by_dir": {"BUY": {"displacement": False, "ratio": 0.4}, "SELL": {"displacement": True, "direction": "SELL", "ratio": 2.0}},
            "mss_by_dir": {"BUY": {"mss_confirmed": False}, "SELL": {"mss_confirmed": True, "timeframe": "M5", "level": 3611.0}},
            "session": {"name": "London", "active": True},
        },
    )
    res_sell = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle, json_path=json_path, csv_path=csv_path, now_utc=later, notify_fn=msgs.append
    )
    assert res_sell["new_signal"] is not None
    assert res_sell["new_signal"]["direction"] == "SELL"


def test_cloud_bot_logs_block_reasons_for_missing_sweep_disp_mss_and_counter_trend(tmp_path, monkeypatch):
    t0 = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)
    m5 = _make_candles([(3600.0, 3602.0, 3599.0, 3601.0)], start=t0, step_min=5)
    bundle = {"M5": m5, "M15": m5, "H1": m5}
    monkeypatch.setattr(
        cloud_xauusd_bot.news_calendar,
        "check_news_calendar",
        lambda **kw: {"news_status": "ok", "news_window_blocked": False, "news_blackout": False, "news_context": None, "same_day_note": None},
    )

    # 1. No Sweep -> BLOCKED_NO_SWEEP
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: {
            "symbol": "XAUUSD",
            "price": 3601.0,
            "trend_h4": "BULLISH",
            "trend_h1": "BULLISH",
            "trend_m15": "BULLISH",
            "atr_m5": 2.0,
            "fvg_touch": {"BUY": {"direction": "BUY", "low": 3599.5, "high": 3601.5}, "SELL": None},
            "displacement_by_dir": {"BUY": {"displacement": True, "direction": "BUY", "ratio": 2.0}, "SELL": {"displacement": False, "ratio": 0.4}},
            "mss_by_dir": {"BUY": {"mss_confirmed": True, "timeframe": "M5", "level": 3600.5}, "SELL": {"mss_confirmed": False}},
            "session": {"name": "New York", "active": True},
        },
    )
    r1 = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle, json_path=tmp_path / "b1.json", csv_path=tmp_path / "b1.csv", now_utc=t0, notify_fn=lambda _: None
    )
    assert r1["new_signal"] is None
    assert r1["block_reason"] == "BLOCKED_NO_SWEEP"

    # 2. Sweep present, H1 aligned, no Disp/MSS -> BLOCKED_NO_DISPLACEMENT_MSS
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: {
            "symbol": "XAUUSD",
            "price": 3601.0,
            "trend_h4": "BULLISH",
            "trend_h1": "BULLISH",
            "trend_m15": "BULLISH",
            "atr_m5": 2.0,
            "sweeps_by_dir": {
                "BUY": {"direction": "BUY", "sweep_level": 3598.2, "sweep_type": "ASIAN_LOW", "sweep_extreme": 3597.0, "label": "Asian Low Sweep", "is_key_level": True},
                "SELL": None,
            },
            "fvg_touch": {"BUY": {"direction": "BUY", "low": 3599.5, "high": 3601.5}, "SELL": None},
            "displacement_by_dir": {"BUY": {"displacement": False, "ratio": 1.1}, "SELL": {"displacement": False, "ratio": 0.4}},
            "mss_by_dir": {"BUY": {"mss_confirmed": False}, "SELL": {"mss_confirmed": False}},
            "session": {"name": "New York", "active": True},
        },
    )
    r2 = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle, json_path=tmp_path / "b2.json", csv_path=tmp_path / "b2.csv", now_utc=t0, notify_fn=lambda _: None
    )
    assert r2["new_signal"] is None
    assert r2["block_reason"] == "BLOCKED_NO_DISPLACEMENT_MSS"

    # 3. Counter-trend SELL against H1 BULLISH without MSS -> BLOCKED_COUNTER_TREND_NO_MSS
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: {
            "symbol": "XAUUSD",
            "price": 3601.0,
            "trend_h4": "BULLISH",
            "trend_h1": "BULLISH",
            "trend_m15": "BEARISH",
            "atr_m5": 2.0,
            "sweeps_by_dir": {
                "BUY": None,
                "SELL": {"direction": "SELL", "sweep_level": 3604.0, "sweep_type": "LONDON_HIGH", "sweep_extreme": 3605.5, "label": "London High Sweep", "is_key_level": True},
            },
            "fvg_touch": {"BUY": None, "SELL": {"direction": "SELL", "low": 3600.0, "high": 3602.0}},
            "displacement_by_dir": {"BUY": {"displacement": False, "ratio": 0.4}, "SELL": {"displacement": True, "direction": "SELL", "ratio": 1.7}},
            "mss_by_dir": {"BUY": {"mss_confirmed": False}, "SELL": {"mss_confirmed": False}},
            "session": {"name": "New York", "active": True},
        },
    )
    r3 = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle, json_path=tmp_path / "b3.json", csv_path=tmp_path / "b3.csv", now_utc=t0, notify_fn=lambda _: None
    )
    assert r3["new_signal"] is None
    assert r3["block_reason"] == "BLOCKED_COUNTER_TREND_NO_MSS"


def test_send_telegram_timeout_does_not_abort_cycle_or_lose_resolution(tmp_path, monkeypatch):
    json_path = tmp_path / "timeout.json"
    csv_path = tmp_path / "timeout.csv"
    t0 = datetime(2026, 12, 28, 7, 15, tzinfo=timezone.utc)

    cloud_xauusd_bot.save_journal(
        [
            {
                "id": 57,
                "created_at": t0.isoformat(),
                "symbol": "XAU/USD",
                "source": "twelvedata",
                "direction": "SELL",
                "entry": 3598.53,
                "sl": 3609.94,
                "tp": 3575.71,
                "risk_usd": 500.0,
                "lot": 0.43,
                "score": 95,
                "triggers": ["trend", "sweep", "fvg", "atr"],
                "trigger_label": "M5 Likidite Alımı + M5 Bearish FVG",
                "session": "Asia",
                "status": "PENDING",
                "resolved_at": None,
                "close_price": None,
                "pnl_r": None,
                "pnl_usd": None,
                "duration_minutes": None,
            }
        ],
        json_path=json_path,
        csv_path=csv_path,
    )

    monkeypatch.setenv("CLOUD_DRY_RUN", "false")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "dummy-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456")

    def _raise_timeout(*args, **kwargs):
        raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(cloud_xauusd_bot.urllib.request, "urlopen", _raise_timeout)
    monkeypatch.setattr(
        cloud_xauusd_bot.news_calendar,
        "check_news_calendar",
        lambda **kw: {"news_status": "ok", "news_window_blocked": False, "news_blackout": False, "news_context": None, "same_day_note": None},
    )
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: {
            "symbol": "XAUUSD",
            "price": 3610.5,
            "trend_h4": "RANGE",
            "trend_h1": "BULLISH",
            "trend_m15": "BULLISH",
            "atr_m5": 2.0,
            "fvg_touch": {"BUY": None, "SELL": None},
            "displacement_by_dir": {"BUY": {"displacement": False, "ratio": 0.5}, "SELL": {"displacement": False, "ratio": 0.5}},
            "mss_by_dir": {"BUY": {"mss_confirmed": False}, "SELL": {"mss_confirmed": False}},
            "session": {"name": "Asia", "active": False},
        },
    )

    m5 = _make_candles([(3599.0, 3611.0, 3598.0, 3610.5)], start=t0 + timedelta(minutes=15), step_min=5)
    bundle = {"M5": m5, "M15": m5, "H1": m5}

    assert cloud_xauusd_bot.send_telegram_message("test") is False

    res = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle,
        json_path=json_path,
        csv_path=csv_path,
        now_utc=t0 + timedelta(minutes=30),
        force_market_open=True,
    )
    assert res["ok"] is True
    assert res["changed"] is True
    assert len(res["resolved"]) == 1
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved[0]["status"] == "SL_HIT"

