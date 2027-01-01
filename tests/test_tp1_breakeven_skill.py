from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend import database, news_calendar, notifier, signal_tracker, xauusd_analyzer
from backend.skills.tp1_breakeven import evaluate_tp1_breakeven_plan, simulate_tp1_breakeven_outcome
from scripts import cloud_xauusd_bot


def _candles(specs: list[tuple[float, float, float]], start: datetime, step_min: int = 5) -> list[dict]:
    return [
        {
            "time": (start + timedelta(minutes=(i + 1) * step_min)).isoformat(),
            "open": float(cl),
            "high": float(h),
            "low": float(l),
            "close": float(cl),
            "tick_volume": 100,
        }
        for i, (h, l, cl) in enumerate(specs)
    ]


def _approved_analysis(price: float = 3600.0, direction: str = "BUY") -> dict:
    other = "SELL" if direction == "BUY" else "BUY"
    trend = "BULLISH" if direction == "BUY" else "BEARISH"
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
                "sweep_level": price - 3.0 if direction == "BUY" else price + 3.0,
                "sweep_type": "M15_SWING_LOW" if direction == "BUY" else "M15_SWING_HIGH",
                "sweep_extreme": price - 3.5 if direction == "BUY" else price + 3.5,
                "label": "M15 Likidite Alımı",
            },
            other: None,
        },
        "fvg_touch": {
            direction: {"direction": direction, "low": price - 2.0, "high": price + 0.5},
            other: None,
        },
        "displacement_by_dir": {
            direction: {"displacement": True, "direction": direction, "ratio": 1.9},
            other: {"displacement": False, "direction": other, "ratio": 0.4},
        },
        "mss_by_dir": {
            direction: {"mss_confirmed": True, "timeframe": "M5", "level": price - 0.5},
            other: {"mss_confirmed": False},
        },
        "session": {"name": "London", "active": True},
    }


def test_buy_and_sell_tp1_breakeven_plan():
    buy_plan = evaluate_tp1_breakeven_plan({"direction": "BUY", "entry": 3500.0, "sl": 3490.0, "tp": 3520.0})
    assert buy_plan == {
        "tp1_price": 3510.0,
        "tp1_rr": 1.0,
        "partial_close_pct": 0.5,
        "be_sl_price": 3500.0,
        "tp2_price": 3520.0,
    }

    sell_plan = evaluate_tp1_breakeven_plan({"direction": "SELL", "entry": 3500.0, "sl": 3508.0, "tp": 3484.0})
    assert sell_plan == {
        "tp1_price": 3492.0,
        "tp1_rr": 1.0,
        "partial_close_pct": 0.5,
        "be_sl_price": 3500.0,
        "tp2_price": 3484.0,
    }


def test_simulate_sl_before_tp1():
    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    sig = {"direction": "BUY", "entry": 3500.0, "sl": 3490.0, "tp": 3520.0, "created_at": t0.isoformat(), "pnl_r": -1.0}
    c = _candles([(3505.0, 3489.0, 3491.0)], start=t0)
    res = simulate_tp1_breakeven_outcome(sig, c)
    assert res["outcome_tag"] == "SL_BEFORE_TP1"
    assert res["tp1_hit"] is False
    assert res["be_triggered"] is False
    assert res["shadow_r"] == -1.0
    assert res["classic_r"] == -1.0
    assert res["delta_r"] == 0.0


def test_simulate_tp1_then_be_saves_trade_vs_classic_sl():
    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    sig = {"direction": "BUY", "entry": 3500.0, "sl": 3490.0, "tp": 3520.0, "created_at": t0.isoformat(), "pnl_r": -1.0}
    c = _candles([
        (3512.0, 3501.0, 3511.0),  # Hits TP1 (3510)
        (3511.0, 3499.0, 3500.0),  # Returns to BE (3500)
        (3500.0, 3488.0, 3489.0),  # Would hit classic SL
    ], start=t0)
    res = simulate_tp1_breakeven_outcome(sig, c)
    assert res["outcome_tag"] == "TP1_THEN_BE"
    assert res["tp1_hit"] is True
    assert res["tp1_hit_at"] == c[0]["time"]
    assert res["be_triggered"] is True
    assert res["shadow_r"] == 0.5
    assert res["classic_r"] == -1.0
    assert res["delta_r"] == 1.5


def test_simulate_tp1_then_tp2_on_sell():
    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    sig = {"direction": "SELL", "entry": 3500.0, "sl": 3510.0, "tp": 3480.0, "created_at": t0.isoformat(), "pnl_r": 2.0}
    c = _candles([
        (3502.0, 3489.0, 3490.0),  # Hits TP1 (3490)
        (3495.0, 3479.0, 3480.0),  # Hits TP2 (3480), never touches BE (3500)
    ], start=t0)
    res = simulate_tp1_breakeven_outcome(sig, c)
    assert res["outcome_tag"] == "TP1_THEN_TP2"
    assert res["tp1_hit"] is True
    assert res["be_triggered"] is True
    assert res["shadow_r"] == 1.5
    assert res["classic_r"] == 2.0
    assert res["delta_r"] == -0.5


def test_same_candle_conflict_is_conservative():
    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    sig = {"direction": "BUY", "entry": 3500.0, "sl": 3490.0, "tp": 3520.0, "created_at": t0.isoformat()}

    # Both SL (3490) and TP1 (3510) touched on same candle -> SL_BEFORE_TP1
    c_sl_tp1 = _candles([(3512.0, 3489.0, 3505.0)], start=t0)
    r1 = simulate_tp1_breakeven_outcome(sig, c_sl_tp1)
    assert r1["outcome_tag"] == "SL_BEFORE_TP1"
    assert r1["shadow_r"] == -1.0

    # TP1 hit on candle 1, then both BE (3500) and TP2 (3520) touched on candle 2 -> TP1_THEN_BE
    c_be_tp2 = _candles([
        (3512.0, 3501.0, 3511.0),
        (3521.0, 3499.0, 3515.0),
    ], start=t0)
    r2 = simulate_tp1_breakeven_outcome(sig, c_be_tp2)
    assert r2["outcome_tag"] == "TP1_THEN_BE"
    assert r2["shadow_r"] == 0.5


def test_insufficient_and_expired_data():
    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    sig = {"direction": "BUY", "entry": 3500.0, "sl": 3490.0, "tp": 3520.0, "created_at": t0.isoformat()}

    for bad_sig, bad_candles in (
        (None, None),
        ({"direction": "BUY"}, []),
        (sig, None),
        (sig, []),
        (sig, [{"high": "bad", "low": None, "close": 1}]),
    ):
        res = simulate_tp1_breakeven_outcome(bad_sig, bad_candles)
        assert res["outcome_tag"] == "INSUFFICIENT_DATA"
        assert res["tp1_hit"] is False
        assert res["delta_r"] == 0.0

    # TP1 hit, then expires at 3505 (+0.5R on remainder) -> 0.5 * 1.0 + 0.5 * 0.5 = +0.75R
    c_exp = _candles([
        (3511.0, 3501.0, 3510.0),
        (3512.0, 3503.0, 3505.0),
    ], start=t0)
    r_exp = simulate_tp1_breakeven_outcome(sig, c_exp)
    assert r_exp["outcome_tag"] == "TP1_THEN_EXPIRED"
    assert r_exp["shadow_r"] == 0.75


def test_shadow_integration_cloud_and_local_preserve_ob_and_logs(tmp_path, monkeypatch, capsys):
    london_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)  # 13:00 IST
    one_candle = [{
        "time": london_utc.isoformat(),
        "open": 3600.0,
        "high": 3601.0,
        "low": 3599.0,
        "close": 3600.0,
        "tick_volume": 100,
    }]
    bundle = {"M5": one_candle, "M15": one_candle, "H1": one_candle}
    ok_news = {"news_window_blocked": False, "news_blackout": False, "news_status": "ok", "news_context": None}

    monkeypatch.setattr(news_calendar, "check_news_calendar", lambda **kwargs: ok_news)
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: _approved_analysis(price=3600.0, direction="BUY"),
    )

    # Cloud side
    cloud_res = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle,
        json_path=tmp_path / "cloud.json",
        csv_path=tmp_path / "cloud.csv",
        now_utc=london_utc,
        notify_fn=lambda _msg: None,
        force_market_open=True,
    )
    assert cloud_res["new_signal"] is not None
    tags = cloud_res["new_signal"]["skill_tags"]
    assert "order_block_mitigation" in tags
    assert tags["tp1_breakeven"]["tp1_rr"] == 1.0
    assert tags["tp1_breakeven"]["partial_close_pct"] == 0.5
    assert tags["tp1_breakeven"]["be_sl_price"] == cloud_res["new_signal"]["entry"]
    assert tags["tp1_breakeven"]["tp2_price"] == cloud_res["new_signal"]["tp"]

    # Local side
    db_path = tmp_path / "local.db"
    database.init_db(db_path)
    monkeypatch.setenv("FEEDRADER_SIGNAL_JOURNAL_PATH", str(tmp_path / "ai_journal.csv"))
    monkeypatch.setattr(xauusd_analyzer, "fetch_mt5_bundle", lambda sym: bundle)
    monkeypatch.setattr(notifier, "dispatch_notification", lambda title, message, **kwargs: None)

    local_res = signal_tracker.run_signal_cycle(db_path=db_path, force=True, now_utc=london_utc)
    assert local_res["new_signal"] is not None
    l_tags = local_res["new_signal"]["skill_tags"]
    assert "order_block_mitigation" in l_tags
    assert l_tags["tp1_breakeven"]["tp1_rr"] == 1.0
    assert l_tags["tp1_breakeven"]["be_sl_price"] == local_res["new_signal"]["entry"]
    assert l_tags["tp1_breakeven"]["tp2_price"] == local_res["new_signal"]["tp"]

    captured = capsys.readouterr().out
    assert "[Cloud AI][Skill:TP1-BE]" in captured
    assert "[MT5 AI][Skill:TP1-BE]" in captured
