from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend import database, news_calendar, notifier, shadow_tracker, signal_tracker, xauusd_analyzer
from backend.main import app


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


def _analysis_no_sweep(price: float = 3600.0) -> dict:
    return {
        "symbol": "XAUUSD",
        "price": price,
        "trend_h4": "BULLISH",
        "trend_h1": "BULLISH",
        "trend_m15": "BULLISH",
        "atr_m5": 2.0,
        "fvg_touch": {"BUY": {"direction": "BUY", "low": price - 2.0, "high": price + 0.5}, "SELL": None},
        "displacement_by_dir": {"BUY": {"displacement": True, "direction": "BUY", "ratio": 1.8}, "SELL": {"displacement": False, "ratio": 0.4}},
        "mss_by_dir": {"BUY": {"mss_confirmed": True, "timeframe": "M5", "level": price - 0.5}, "SELL": {"mss_confirmed": False}},
        "session": {"name": "London", "active": True},
    }


def _analysis_no_disp_mss(price: float = 3610.0) -> dict:
    return {
        "symbol": "XAUUSD",
        "price": price,
        "trend_h4": "BEARISH",
        "trend_h1": "BEARISH",
        "trend_m15": "BEARISH",
        "atr_m5": 2.0,
        "sweeps_by_dir": {
            "BUY": None,
            "SELL": {"direction": "SELL", "sweep_level": price + 3.0, "sweep_type": "M15_SWING_HIGH", "sweep_extreme": price + 3.5, "label": "M15 Sweep"},
        },
        "fvg_touch": {"BUY": None, "SELL": {"direction": "SELL", "low": price - 0.5, "high": price + 2.0}},
        "displacement_by_dir": {"BUY": {"displacement": False, "ratio": 0.3}, "SELL": {"displacement": False, "ratio": 1.1}},
        "mss_by_dir": {"BUY": {"mss_confirmed": False}, "SELL": {"mss_confirmed": False}},
        "session": {"name": "New York", "active": True},
    }


def test_shadow_deduplication_and_csv_persistence(tmp_path):
    db_path = tmp_path / "shadow.db"
    csv_path = tmp_path / "shadow.csv"
    database.init_db(db_path)

    settings = {**database.DEFAULT_SETTINGS, "signal_rr_ratio": 2.0}
    t0 = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
    news_ctx = {"news_context": "Core PCE (1sa önce)"}

    # 1. First BLOCKED_NO_SWEEP BUY -> recorded
    s1 = shadow_tracker.record_blocked_shadow_signal(
        _analysis_no_sweep(3600.0),
        settings,
        block_reason="BLOCKED_NO_SWEEP",
        source="MT5",
        now_utc=t0,
        news_status=news_ctx,
        db_path=db_path,
        csv_path=csv_path,
    )
    assert s1 is not None
    assert s1["direction"] == "BUY"
    assert s1["block_reason"] == "BLOCKED_NO_SWEEP"
    assert s1["status"] == "SHADOW_PENDING"
    assert s1["news_context"] == "Core PCE (1sa önce)"
    # Verify 1:2 R:R
    risk = s1["entry_price"] - s1["sl_price"]
    assert risk > 0
    assert round(s1["tp_price"] - s1["entry_price"], 2) == round(risk * 2.0, 2)

    # 2. Same direction + same reason within 15 min -> deduplicated (ignored)
    dup = shadow_tracker.record_blocked_shadow_signal(
        _analysis_no_sweep(3601.5),
        settings,
        block_reason="BLOCKED_NO_SWEEP",
        source="MT5",
        now_utc=t0 + timedelta(minutes=10),
        db_path=db_path,
        csv_path=csv_path,
    )
    assert dup is None

    # 3. Same direction + same reason after 16 min -> allowed
    later = shadow_tracker.record_blocked_shadow_signal(
        _analysis_no_sweep(3602.0),
        settings,
        block_reason="BLOCKED_NO_SWEEP",
        source="MT5",
        now_utc=t0 + timedelta(minutes=16),
        db_path=db_path,
        csv_path=csv_path,
    )
    assert later is not None

    # 4. Different block_reason (SELL BLOCKED_NO_DISPLACEMENT_MSS) within 15 min -> allowed
    s2 = shadow_tracker.record_blocked_shadow_signal(
        _analysis_no_disp_mss(3610.0),
        settings,
        block_reason="BLOCKED_NO_DISPLACEMENT_MSS",
        source="MT5",
        now_utc=t0 + timedelta(minutes=5),
        db_path=db_path,
        csv_path=csv_path,
    )
    assert s2 is not None
    assert s2["direction"] == "SELL"
    assert s2["block_reason"] == "BLOCKED_NO_DISPLACEMENT_MSS"

    # 5. Untracked block reason -> ignored
    ignored = shadow_tracker.record_blocked_shadow_signal(
        _analysis_no_sweep(3600.0),
        settings,
        block_reason="BLOCKED_LOW_SCORE",
        now_utc=t0 + timedelta(minutes=20),
        db_path=db_path,
        csv_path=csv_path,
    )
    assert ignored is None

    assert csv_path.exists()
    with csv_path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 3


def test_shadow_silent_resolution_summary_and_no_telegram(tmp_path, monkeypatch):
    db_path = tmp_path / "shadow_res.db"
    csv_path = tmp_path / "shadow_res.csv"
    database.init_db(db_path)

    sent_telegram = []
    monkeypatch.setattr(
        notifier,
        "dispatch_notification",
        lambda **kwargs: sent_telegram.append(kwargs) or {"ok": True},
    )

    t0 = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
    # BUY blocked by NO_SWEEP: entry 3600, sl 3596, tp 3608
    s_sl = database.create_shadow_signal(
        {
            "timestamp_utc": t0.isoformat(),
            "source": "MT5",
            "direction": "BUY",
            "block_reason": "BLOCKED_NO_SWEEP",
            "entry_price": 3600.0,
            "sl_price": 3596.0,
            "tp_price": 3608.0,
            "displacement_ratio": 1.7,
            "mss_confirmed": True,
        },
        db_path=db_path,
    )
    # SELL blocked by NO_DISPLACEMENT_MSS: entry 3600, sl 3604, tp 3592
    s_tp = database.create_shadow_signal(
        {
            "timestamp_utc": t0.isoformat(),
            "source": "MT5",
            "direction": "SELL",
            "block_reason": "BLOCKED_NO_DISPLACEMENT_MSS",
            "entry_price": 3600.0,
            "sl_price": 3604.0,
            "tp_price": 3592.0,
            "displacement_ratio": 1.1,
            "mss_confirmed": False,
        },
        db_path=db_path,
    )

    # Prior candle at t0 (must be ignored), then post-creation candle drops to 3591.5 -> hits BUY SL (3596) & SELL TP (3592)
    candles = _make_candles(
        [
            (3600.0, 3609.0, 3599.0, 3600.0),  # t0 itself -> ignored
            (3600.0, 3601.0, 3591.5, 3592.0),  # t0 + 5m -> hits both
        ],
        start=t0,
        step_min=5,
    )
    resolved = shadow_tracker.resolve_pending_shadow_signals(
        candles, db_path=db_path, csv_path=csv_path, now_utc=t0 + timedelta(minutes=10)
    )
    by_id = {r["id"]: r for r in resolved}
    assert by_id[s_sl["id"]]["status"] == "SHADOW_SL_HIT"
    assert by_id[s_sl["id"]]["exit_price"] == 3596.0
    assert by_id[s_tp["id"]]["status"] == "SHADOW_TP_HIT"
    assert by_id[s_tp["id"]]["exit_price"] == 3592.0

    # Zero Telegram notifications sent!
    assert sent_telegram == []

    summary = shadow_tracker.compute_shadow_summary(db_path=db_path)
    assert summary["total"] == 2
    assert summary["sl_hit"] == 1
    assert summary["tp_hit"] == 1
    assert summary["pending"] == 0
    assert summary["saved_rate"] == 50.0
    reasons = {r["block_reason"]: r for r in summary["by_reason"]}
    assert reasons["BLOCKED_NO_SWEEP"]["sl_hit"] == 1
    assert reasons["BLOCKED_NO_SWEEP"]["tp_hit"] == 0
    assert reasons["BLOCKED_NO_DISPLACEMENT_MSS"]["tp_hit"] == 1
    assert reasons["BLOCKED_NO_DISPLACEMENT_MSS"]["sl_hit"] == 0


def test_signal_tracker_cycle_records_shadow_silently_and_api_summary(tmp_path, monkeypatch):
    db_path = tmp_path / "cycle_shadow.db"
    shadow_csv = tmp_path / "cycle_shadow.csv"
    journal_csv = tmp_path / "cycle_journal.csv"
    database.init_db(db_path)
    monkeypatch.setenv("FEEDRADER_DB_PATH", str(db_path))
    monkeypatch.setenv("FEEDRADER_SHADOW_CSV_PATH", str(shadow_csv))
    monkeypatch.setenv("FEEDRADER_SIGNAL_JOURNAL_PATH", str(journal_csv))

    t0 = datetime(2026, 12, 24, 11, 0, tzinfo=timezone.utc)
    m5 = _make_candles([(3600.0, 3601.5, 3599.0, 3600.5)], start=t0 - timedelta(minutes=10), step_min=5)
    monkeypatch.setattr(xauusd_analyzer, "fetch_mt5_bundle", lambda sym: {"M5": m5, "M15": m5, "H1": m5})
    monkeypatch.setattr(xauusd_analyzer, "analyze_structure", lambda *a, **kw: _analysis_no_sweep(3600.5))
    monkeypatch.setattr(
        news_calendar,
        "check_news_calendar",
        lambda **kw: {"news_status": "ok", "news_window_blocked": False, "news_blackout": False, "news_context": None},
    )
    sent = []
    monkeypatch.setattr(notifier, "dispatch_notification", lambda **kw: sent.append(kw) or {"ok": True})

    res = signal_tracker.run_signal_cycle(db_path=db_path, force=True, now_utc=t0)
    assert res["ok"] is True
    assert res["block_reason"] == "BLOCKED_NO_SWEEP"
    assert res["new_signal"] is None
    assert sent == []  # No Telegram on blocked shadow signal

    with TestClient(app) as client:
        r = client.get("/api/shadow-summary")
        assert r.status_code == 200
        body = r.json()
        assert body["summary"]["total"] == 1
        assert body["summary"]["pending"] == 1
        assert body["signals"][0]["block_reason"] == "BLOCKED_NO_SWEEP"
