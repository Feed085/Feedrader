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


def test_mtf_h1_trend_bonus_and_counter_trend_penalty():
    settings = {
        **database.DEFAULT_SETTINGS,
        "signal_min_score": 80,
        "signal_risk_pct": 0.5,
    }
    base_analysis = {
        "symbol": "XAUUSD",
        "price": 2642.50,
        "trend_m15": "RANGE",
        "atr_m5": 2.0,
        "sweep_m15": {"direction": "BUY", "swept_level": 2639.0, "sweep_extreme": 2638.5},
        "sweep_m5": None,
        "fvg_touch": {"BUY": {"direction": "BUY", "low": 2640.5, "high": 2643.0}, "SELL": None},
        "last_swing_low": 2638.5,
        "last_swing_high": 2648.0,
        "session": {"name": "New York (08:30 Penceresi)", "active": True, "is_ny_830": True},
    }
    # Base BUY score = Sweep(25) + FVG(30) + Session(15) + ATR(10) = 80
    # H1 BEARISH -> counter-trend penalty (-15) => 65 (< 80, filtered out!)
    counter = {**base_analysis, "trend_h1": "BEARISH"}
    assert signal_engine.build_signal_candidate(counter, settings) is None

    # H1 RANGE -> neutral => 80 (passes!)
    neutral = {**base_analysis, "trend_h1": "RANGE"}
    cand_neutral = signal_engine.build_signal_candidate(neutral, settings)
    assert cand_neutral is not None
    assert cand_neutral["score"] == 80

    # H1 BULLISH -> trend(+20) + h1_bonus(+10) capped at 100
    aligned = {**base_analysis, "trend_h1": "BULLISH"}
    cand_aligned = signal_engine.build_signal_candidate(aligned, settings)
    assert cand_aligned is not None
    assert cand_aligned["score"] == 100


def test_pdh_pdl_and_asian_range_key_level_sweep():
    # Previous day (Dec 21): High 2650, Low 2630
    prev_day = _make_candles(
        [(2635, 2650, 2632, 2642), (2642, 2646, 2630, 2640)],
        start=datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc),
        step_min=60,
    )
    # Current day (Dec 22): Asian range 00:00-06:00 High 2644, Low 2636
    asian = _make_candles(
        [(2640, 2644, 2638, 2642), (2642, 2643, 2636, 2639)],
        start=datetime(2026, 12, 22, 1, 0, tzinfo=timezone.utc),
        step_min=60,
    )
    # Post-Asian candle sweeps PDL (2630) and closes back above 2630
    sweep_pdl = _make_candles(
        [(2634, 2636, 2628.5, 2632.0)],
        start=datetime(2026, 12, 22, 13, 0, tzinfo=timezone.utc),
        step_min=60,
    )
    all_c = prev_day + asian + sweep_pdl
    pdh_pdl = xauusd_analyzer.compute_pdh_pdl(all_c)
    assert pdh_pdl == {"date": "2026-12-21", "pdh": 2650.0, "pdl": 2630.0}

    ar = xauusd_analyzer.compute_asian_range(all_c)
    assert ar == {"date": "2026-12-22", "high": 2644.0, "low": 2636.0}

    ks = xauusd_analyzer.detect_key_level_sweep(all_c, pdh_pdl=pdh_pdl, asian_range=ar, recent_bars=2)
    assert ks is not None
    assert ks["label"] == "PDL Sweep"
    assert ks["direction"] == "BUY"

    # Also test Asian Low Sweep without PDH/PDL sweep
    sweep_asia = _make_candles(
        [(2638, 2639, 2634.5, 2637.5)],
        start=datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc),
        step_min=60,
    )
    ks_asia = xauusd_analyzer.detect_key_level_sweep(prev_day + asian + sweep_asia, pdh_pdl=pdh_pdl, asian_range=ar, recent_bars=1)
    assert ks_asia is not None
    assert ks_asia["label"] == "Asian Low Sweep"
    assert ks_asia["direction"] == "BUY"

    # Verify +10 bonus and trigger_label in signal_engine
    analysis = {
        "symbol": "XAUUSD",
        "price": 2637.5,
        "trend_h1": "RANGE",
        "trend_m15": "RANGE",
        "atr_m5": 2.0,
        "key_sweep": ks_asia,
        "sweep_m15": None,
        "sweep_m5": None,
        "fvg_touch": {"BUY": {"direction": "BUY", "low": 2636.0, "high": 2638.0}, "SELL": None},
        "last_swing_low": 2634.5,
        "last_swing_high": 2644.0,
        "session": {"name": "London", "active": True, "is_ny_830": False},
        "displacement": True,
        "displacement_info": {"displacement": True, "direction": "BUY", "ratio": 2.1},
    }
    # Score = key_sweep(25+10) + FVG(30) + Session(15) + ATR(10) = 90
    cand = signal_engine.build_signal_candidate(analysis, {**database.DEFAULT_SETTINGS, "signal_min_score": 80})
    assert cand is not None
    assert cand["score"] == 90
    assert cand["displacement"] is True
    assert "Asian Low Sweep" in cand["trigger_label"]
    assert "Displacement" in cand["trigger_label"]


def test_displacement_detection():
    # 14 small candles with body size 1.0
    small = [(2600, 2601.5, 2599.5, 2601) for _ in range(14)]
    no_disp = xauusd_analyzer.detect_displacement(_make_candles(small + [(2601, 2602.5, 2600.5, 2602.0)]))
    assert no_disp["displacement"] is False

    # Big breakout candle with body size 3.0 (3.0x > 1.5x average body 1.0)
    with_disp = xauusd_analyzer.detect_displacement(_make_candles(small + [(2601, 2604.5, 2600.8, 2604.0)]))
    assert with_disp["displacement"] is True
    assert with_disp["direction"] == "BUY"
    assert with_disp["ratio"] >= 1.5


def test_broker_utc_offset_and_strict_post_entry_resolution():
    # Real bug reproduction: broker UTC+3 tick at 20:24 while true UTC is 17:24 -> +10800s offset
    real_utc = datetime(2026, 12, 22, 17, 24, 25, tzinfo=timezone.utc)
    broker_tick = datetime(2026, 12, 22, 20, 24, 24, tzinfo=timezone.utc)
    offset = xauusd_analyzer._compute_broker_offset_seconds(broker_tick.timestamp(), now_epoch=real_utc.timestamp())
    assert offset == 10800  # +3h

    # A stale 14:25 UTC candle (labeled 17:25 in broker time) must normalize to 14:25 UTC
    raw_broker_bar = datetime(2026, 12, 22, 17, 25, 0, tzinfo=timezone.utc).timestamp()
    true_bar_utc = datetime.fromtimestamp(raw_broker_bar - offset, tz=timezone.utc)
    assert true_bar_utc == datetime(2026, 12, 22, 14, 25, 0, tzinfo=timezone.utc)

    # Signal created at 17:18:38 UTC (BUY @ 3590.97, SL 3588.52, TP 3595.87)
    created = datetime(2026, 12, 22, 17, 18, 38, tzinfo=timezone.utc)
    now = datetime(2026, 12, 22, 17, 21, 0, tzinfo=timezone.utc)
    sig = {
        "created_at": created.isoformat(),
        "direction": "BUY",
        "entry": 3590.97,
        "sl": 3588.52,
        "tp": 3595.87,
        "risk_usd": 500.0,
    }
    # Prior bar (14:25), formation bar (17:15), and exact-timestamp bar (17:18:38) hitting TP must ALL be ignored!
    # Also a future-shifted bar (17:25 > now 17:21) must be ignored!
    candles_no_real_hit = [
        {"time": true_bar_utc.isoformat(), "open": 3594.0, "high": 3598.0, "low": 3593.0, "close": 3596.0},
        {"time": datetime(2026, 12, 22, 17, 15, 0, tzinfo=timezone.utc).isoformat(), "open": 3593.0, "high": 3596.5, "low": 3589.8, "close": 3590.8},
        {"time": created.isoformat(), "open": 3590.9, "high": 3596.0, "low": 3590.0, "close": 3590.8},
        {"time": datetime(2026, 12, 22, 17, 25, 0, tzinfo=timezone.utc).isoformat(), "open": 3591.0, "high": 3596.5, "low": 3590.0, "close": 3595.9},
        {"time": datetime(2026, 12, 22, 17, 20, 0, tzinfo=timezone.utc).isoformat(), "open": 3590.8, "high": 3591.2, "low": 3589.6, "close": 3590.8},
    ]
    assert signal_tracker.evaluate_signal_resolution(sig, candles_no_real_hit, now_utc=now) is None

    # Only when a strictly later bar (17:20 <= now 17:25) hits TP does it resolve as TP_HIT
    candles_real_hit = [
        {"time": datetime(2026, 12, 22, 17, 20, 0, tzinfo=timezone.utc).isoformat(), "open": 3590.8, "high": 3596.2, "low": 3590.5, "close": 3596.0},
    ]
    out = signal_tracker.evaluate_signal_resolution(sig, candles_real_hit, now_utc=datetime(2026, 12, 22, 17, 25, 0, tzinfo=timezone.utc))
    assert out is not None
    assert out["status"] == "TP_HIT"
    assert out["close_price"] == 3595.87


def test_pending_same_direction_blocks_duplicate_but_allows_opposite():
    t0 = datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc)
    later = t0 + timedelta(hours=3)  # Well past 45-min cooldown
    settings = {**database.DEFAULT_SETTINGS, "signal_min_score": 80, "signal_cooldown_min": 45}

    existing_buy = {
        "id": 10,
        "created_at": t0.isoformat(),
        "symbol": "XAUUSD",
        "direction": "BUY",
        "entry": 3590.0,  # Far from 3610.0 so cooldown price band wouldn't catch it
        "status": "PENDING",
    }
    buy_analysis = {
        "symbol": "XAUUSD",
        "price": 3610.0,
        "trend_h1": "BULLISH",
        "trend_m15": "BULLISH",
        "atr_m5": 2.0,
        "sweep_m15": {"direction": "BUY", "swept_level": 3606.0, "sweep_extreme": 3605.5},
        "fvg_touch": {"BUY": {"direction": "BUY", "low": 3608.0, "high": 3611.0}, "SELL": None},
        "session": {"name": "London", "active": True},
    }
    # Same direction BUY while PENDING BUY exists -> BLOCKED!
    assert signal_engine.build_signal_candidate(buy_analysis, settings, recent_signals=[existing_buy], now_utc=later) is None

    # Opposite direction SELL while PENDING BUY exists -> ALLOWED!
    sell_analysis = {
        "symbol": "XAUUSD",
        "price": 3610.0,
        "trend_h1": "BEARISH",
        "trend_m15": "BEARISH",
        "atr_m5": 2.0,
        "sweep_m15": {"direction": "SELL", "swept_level": 3614.0, "sweep_extreme": 3614.5},
        "fvg_touch": {"BUY": None, "SELL": {"direction": "SELL", "low": 3609.0, "high": 3612.0}},
        "session": {"name": "London", "active": True},
    }
    sell_cand = signal_engine.build_signal_candidate(sell_analysis, settings, recent_signals=[existing_buy], now_utc=later)
    assert sell_cand is not None
    assert sell_cand["direction"] == "SELL"

    # Once BUY is resolved (SL_HIT), a new BUY is ALLOWED again!
    resolved_buy = {**existing_buy, "status": "SL_HIT"}
    buy_again = signal_engine.build_signal_candidate(buy_analysis, settings, recent_signals=[resolved_buy], now_utc=later)
    assert buy_again is not None
    assert buy_again["direction"] == "BUY"
