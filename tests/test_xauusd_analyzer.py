from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend import database, notifier, signal_engine, signal_tracker, xauusd_analyzer
from backend.main import app


def _make_candles(specs: list[tuple[float, float, float, float]], start: datetime | None = None, step_min: int = 5) -> list[dict]:
    base = start or datetime(2026, 12, 22, 13, 0, tzinfo=timezone.utc)
    out = []
    for i, (o, h, l, c) in enumerate(specs):
        out.append(
            {
                "time": (base + timedelta(minutes=i * step_min)).isoformat(),
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
                "tick_volume": 100,
            }
        )
    return out


def test_swing_and_trend_detection_bullish_and_bearish():
    bull_specs = [
        (2600, 2602, 2599, 2601),
        (2601, 2603, 2600, 2602),
        (2602, 2608, 2601, 2607),  # Swing High 1 = 2608
        (2607, 2607, 2603, 2604),
        (2604, 2605, 2600.5, 2603),  # Swing Low 1 = 2600.5
        (2603, 2607, 2603, 2606),
        (2606, 2612, 2605, 2611),  # Swing High 2 = 2612 (HH)
        (2611, 2611, 2607, 2608),
        (2608, 2609, 2604, 2606),  # Swing Low 2 = 2604 (HL > 2602)
        (2606, 2610, 2606, 2609),
        (2609, 2615, 2608, 2614),
    ]
    assert xauusd_analyzer.detect_trend(_make_candles(bull_specs), lookback=2) == "BULLISH"

    bear_specs = [(2700 - (o - 2600), 2700 - (l - 2600), 2700 - (h - 2600), 2700 - (c - 2600)) for o, h, l, c in bull_specs]
    assert xauusd_analyzer.detect_trend(_make_candles(bear_specs), lookback=2) == "BEARISH"


def test_fvg_detection_and_mitigation():
    # Bullish FVG between candle 0 high (2602) and candle 2 low (2605)
    candles_open = _make_candles([
        (2600, 2602, 2599, 2601),
        (2601, 2606, 2601, 2605.5),
        (2605.5, 2608, 2605, 2607),
        (2607, 2607.5, 2604.2, 2606),  # Taps into FVG without closing below 2602
    ])
    fvgs = xauusd_analyzer.detect_unmitigated_fvgs(candles_open)
    assert len(fvgs) == 1
    assert fvgs[0]["direction"] == "BUY"
    assert fvgs[0]["low"] == 2602.0
    assert fvgs[0]["high"] == 2605.0
    touch = xauusd_analyzer.find_fvg_touch(candles_open, fvgs, "BUY")
    assert touch is not None

    # Now close below 2602 -> invalidated (mitigated)
    candles_mitigated = _make_candles([
        (2600, 2602, 2599, 2601),
        (2601, 2606, 2601, 2605.5),
        (2605.5, 2608, 2605, 2607),
        (2606, 2606, 2600, 2601.0),
    ])
    assert xauusd_analyzer.detect_unmitigated_fvgs(candles_mitigated) == []


def test_liquidity_sweep_detection():
    candles = _make_candles([
        (2610, 2612, 2608, 2611),
        (2611, 2611, 2606, 2607),
        (2607, 2608, 2602, 2605),  # Prior Swing Low = 2602
        (2605, 2609, 2604, 2608),
        (2608, 2612, 2607, 2611),
        (2611, 2613, 2609, 2610),
        (2610, 2610, 2606, 2607),
        (2607, 2607, 2600.5, 2604.5),  # Wick below 2602, close above 2602 -> Bullish Sweep!
        (2604.5, 2608, 2604, 2607),
    ])
    sweep = xauusd_analyzer.detect_liquidity_sweep(candles, lookback=2, recent_bars=3)
    assert sweep is not None
    assert sweep["direction"] == "BUY"
    assert sweep["swept_level"] == 2602.0
    assert sweep["sweep_extreme"] == 2600.5


def test_session_lot_score_and_cooldown():
    # NY 08:30 EST (UTC-5) in December = 13:30 UTC
    ny_time = datetime(2026, 12, 22, 13, 30, tzinfo=timezone.utc)
    sess = xauusd_analyzer.detect_active_session(ny_time)
    assert sess["active"] is True
    assert sess["is_ny_830"] is True
    assert "08:30" in sess["name"]

    # Prompt example: entry 2642.50, sl 2638.00 ($4.50 dist), $25 risk -> 0.05 lot
    assert signal_engine.compute_lot_size(2642.50, 2638.00, 25.0, "XAUUSD") == 0.05

    analysis = {
        "symbol": "XAUUSD",
        "price": 2642.50,
        "trend_h1": "BULLISH",
        "trend_m15": "BULLISH",
        "atr_m5": 2.0,
        "sweep_m15": {"direction": "BUY", "swept_level": 2639.0, "sweep_extreme": 2638.5},
        "sweep_m5": None,
        "fvg_touch": {"BUY": {"direction": "BUY", "low": 2640.5, "high": 2643.0}, "SELL": None},
        "last_swing_low": 2638.5,
        "last_swing_high": 2648.0,
        "session": sess,
    }
    settings_5k = {
        **database.DEFAULT_SETTINGS,
        "starting_balance": 5000.0,
        "single_trade_risk_limit": 60.0,
        "signal_risk_pct": 0.5,
        "signal_min_score": 80,
        "signal_rr_ratio": 2.0,
        "signal_cooldown_min": 45,
    }
    cand = signal_engine.build_signal_candidate(analysis, settings_5k, recent_signals=[], now_utc=ny_time)
    assert cand is not None
    assert cand["direction"] == "BUY"
    assert cand["score"] == 100
    assert cand["risk_usd"] == 25.0
    assert cand["lot"] == 0.05
    assert cand["tp"] > cand["entry"] > cand["sl"]

    # Cooldown prevents duplicate signal in same direction/zone within 45 min
    dup = signal_engine.build_signal_candidate(
        analysis, settings_5k, recent_signals=[cand], now_utc=ny_time + timedelta(minutes=15)
    )
    assert dup is None


def test_shadow_journal_resolution_tp_sl_expired_and_csv(tmp_path, monkeypatch):
    db_path = tmp_path / "sig.db"
    journal_path = tmp_path / "ai_signal_journal.csv"
    database.init_db(db_path)
    monkeypatch.setenv("FEEDRADER_SIGNAL_JOURNAL_PATH", str(journal_path))

    sent = []
    monkeypatch.setattr(
        notifier,
        "dispatch_notification",
        lambda **kwargs: sent.append(kwargs) or {"ok": True},
    )

    t0 = datetime(2026, 12, 22, 13, 30, tzinfo=timezone.utc)
    s_tp = database.create_ai_signal(
        {
            "created_at": t0.isoformat(),
            "symbol": "XAUUSD",
            "direction": "BUY",
            "entry": 2642.50,
            "sl": 2638.00,
            "tp": 2651.50,
            "risk_usd": 25.0,
            "lot": 0.05,
            "score": 90,
            "triggers": ["trend", "sweep", "fvg", "session"],
            "trigger_label": "M15 Likidite Alımı + M5 Bullish FVG",
            "session": "New York (08:30 Penceresi)",
        },
        db_path=db_path,
    )
    s_sl = database.create_ai_signal(
        {
            "created_at": t0.isoformat(),
            "symbol": "XAUUSD",
            "direction": "SELL",
            "entry": 2642.50,
            "sl": 2647.00,
            "tp": 2633.50,
            "risk_usd": 25.0,
            "lot": 0.05,
            "score": 85,
            "triggers": ["trend", "fvg"],
            "trigger_label": "M5 Bearish FVG",
            "session": "London",
        },
        db_path=db_path,
    )
    s_exp = database.create_ai_signal(
        {
            "created_at": (t0 - timedelta(hours=26)).isoformat(),
            "symbol": "XAUUSD",
            "direction": "BUY",
            "entry": 2642.50,
            "sl": 2630.00,
            "tp": 2667.50,
            "risk_usd": 25.0,
            "lot": 0.02,
            "score": 80,
            "triggers": ["fvg"],
            "trigger_label": "M5 Bullish FVG",
            "session": "Asia",
        },
        db_path=db_path,
    )

    candles = _make_candles(
        [
            (2642.5, 2644.0, 2641.0, 2643.5),
            (2643.5, 2652.0, 2643.0, 2651.0),  # Hits s_tp TP (2651.5) AND s_sl SL (2647.0)!
        ],
        start=t0,
        step_min=15,
    )
    resolved = signal_tracker.resolve_pending_signals(candles, db_path=db_path, notify=True, now_utc=t0 + timedelta(minutes=30))
    by_id = {r["id"]: r for r in resolved}
    assert by_id[s_tp["id"]]["status"] == "TP_HIT"
    assert by_id[s_tp["id"]]["pnl_r"] == 2.0
    assert by_id[s_tp["id"]]["pnl_usd"] == 50.0
    assert by_id[s_sl["id"]]["status"] == "SL_HIT"
    assert by_id[s_sl["id"]]["pnl_r"] == -1.0
    assert by_id[s_sl["id"]]["pnl_usd"] == -25.0
    assert by_id[s_exp["id"]]["status"] == "EXPIRED"
    assert by_id[s_exp["id"]]["pnl_r"] == 0.0

    # Verify CSV journal file written cleanly
    assert journal_path.exists()
    with journal_path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 3

    # Verify Telegram result notifications sent
    assert len(sent) == 3
    assert any("TP_HIT (TUTTU)" in c["title"] for c in sent)
    assert any("SL_HIT (TUTMADI)" in c["title"] for c in sent)

    stats = signal_tracker.compute_signal_stats(database.list_ai_signals(db_path=db_path))
    assert stats["tp_hit"] == 1
    assert stats["sl_hit"] == 1
    assert stats["expired"] == 1
    assert stats["win_rate"] == 50.0
    assert stats["net_r"] == 1.0
    assert stats["net_usd"] == 25.0


def test_signals_api_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("FEEDRADER_DB_PATH", str(tmp_path / "api_sig.db"))
    monkeypatch.setenv("FEEDRADER_SIGNAL_JOURNAL_PATH", str(tmp_path / "api_journal.csv"))

    with TestClient(app) as client:
        r_get = client.get("/api/signals")
        assert r_get.status_code == 200
        assert r_get.json()["enabled"] is True
        assert r_get.json()["stats"]["total"] == 0

        r_tog = client.post("/api/signals/toggle", json={"enabled": False})
        assert r_tog.status_code == 200
        assert r_tog.json()["enabled"] is False

        r_scan = client.post("/api/signals/scan")
        assert r_scan.status_code == 200
        assert "ok" in r_scan.json()
