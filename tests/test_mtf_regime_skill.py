from __future__ import annotations

from datetime import datetime, timezone

from backend import database, news_calendar, notifier, signal_tracker, xauusd_analyzer
from backend.skills.mtf_regime_alignment import evaluate_mtf_regime_alignment
from scripts import cloud_xauusd_bot


def _trend_candles(start: float, step: float, count: int = 60) -> list[dict]:
    out = []
    for i in range(count):
        close = start + i * step
        out.append({
            "open": close - step * 0.5,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
        })
    return out


def _flat_candles(price: float = 3500.0, count: int = 60) -> list[dict]:
    return [
        {"open": price, "high": price + 0.5, "low": price - 0.5, "close": price}
        for _ in range(count)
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


def test_full_alignment_buy_and_sell():
    bull = _trend_candles(3400.0, 2.0, 60)
    bear = _trend_candles(3600.0, -2.0, 60)

    res_buy = evaluate_mtf_regime_alignment("BUY", candles_h4=bull, candles_h1=bull, candles_m15=bull)
    assert res_buy == {
        "h4_bias": "BULLISH",
        "h1_bias": "BULLISH",
        "m15_bias": "BULLISH",
        "h4_available": True,
        "regime_score": 100,
        "regime_label": "FULL_ALIGNMENT",
        "is_counter_trend_trap": False,
        "regime_passed": True,
    }

    res_sell = evaluate_mtf_regime_alignment("SELL", candles_h4=bear, candles_h1=bear, candles_m15=bear)
    assert res_sell["regime_score"] == 100
    assert res_sell["regime_label"] == "FULL_ALIGNMENT"
    assert res_sell["is_counter_trend_trap"] is False
    assert res_sell["regime_passed"] is True


def test_partial_alignment_and_h4_missing_fallback():
    bull = _trend_candles(3400.0, 2.0, 60)
    flat = _flat_candles(3500.0, 60)

    # H4 missing (None -> +20, h4_available=False), H1 BULLISH (+35), M15 BULLISH (+20) => 75 (PARTIAL_ALIGNMENT, passed)
    res = evaluate_mtf_regime_alignment("BUY", candles_h4=None, candles_h1=bull, candles_m15=bull)
    assert res["h4_available"] is False
    assert res["h4_bias"] is None
    assert res["h1_bias"] == "BULLISH"
    assert res["m15_bias"] == "BULLISH"
    assert res["regime_score"] == 75
    assert res["regime_label"] == "PARTIAL_ALIGNMENT"
    assert res["is_counter_trend_trap"] is False
    assert res["regime_passed"] is True

    # H4 NEUTRAL (+20), H1 BULLISH (+35), M15 BEARISH (0) => 55 (PARTIAL_ALIGNMENT, passed=False)
    bear = _trend_candles(3600.0, -2.0, 60)
    res2 = evaluate_mtf_regime_alignment("BUY", candles_h4=flat, candles_h1=bull, candles_m15=bear)
    assert res2["regime_score"] == 55
    assert res2["regime_label"] == "PARTIAL_ALIGNMENT"
    assert res2["is_counter_trend_trap"] is False
    assert res2["regime_passed"] is False


def test_counter_trend_trap_buy_with_h4_bearish():
    bull = _trend_candles(3400.0, 2.0, 60)
    bear = _trend_candles(3600.0, -2.0, 60)

    res = evaluate_mtf_regime_alignment("BUY", candles_h4=bear, candles_h1=bull, candles_m15=bull)
    assert res["h4_bias"] == "BEARISH"
    assert res["h1_bias"] == "BULLISH"
    assert res["m15_bias"] == "BULLISH"
    assert res["regime_score"] == 55  # 0 + 35 + 20
    assert res["regime_label"] == "COUNTER_TREND_TRAP"
    assert res["is_counter_trend_trap"] is True
    assert res["regime_passed"] is False


def test_range_or_chop_when_two_or_more_neutral():
    flat = _flat_candles(3500.0, 60)
    bull = _trend_candles(3400.0, 2.0, 60)

    res = evaluate_mtf_regime_alignment("BUY", candles_h4=flat, candles_h1=flat, candles_m15=bull)
    assert res["regime_label"] == "RANGE_OR_CHOP"
    assert res["regime_score"] == 55  # 20 + 15 + 20
    assert res["is_counter_trend_trap"] is False
    assert res["regime_passed"] is False


def test_insufficient_and_malformed_data():
    for direction, h4, h1, m15 in (
        ("BUY", None, None, None),
        ("BUY", [], [], []),
        ("HOLD", _flat_candles(), _flat_candles(), _flat_candles()),
        ("BUY", [{"close": "bad"}] * 10, [{"close": None}] * 10, [{"close": 1.0}]),
    ):
        res = evaluate_mtf_regime_alignment(direction, candles_h4=h4, candles_h1=h1, candles_m15=m15)
        assert res["regime_label"] == "INSUFFICIENT_DATA"
        assert res["regime_score"] == 0
        assert res["regime_passed"] is False
        assert res["is_counter_trend_trap"] is False


def test_shadow_integration_preserves_all_skills_and_logs(tmp_path, monkeypatch, capsys):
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

    # Cloud side: NOT blocked even with INSUFFICIENT_DATA MTF tag
    cloud_res = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle,
        json_path=tmp_path / "cloud.json",
        csv_path=tmp_path / "cloud.csv",
        now_utc=london_utc,
        notify_fn=lambda _msg: None,
        force_market_open=True,
    )
    assert cloud_res["new_signal"] is not None
    c_tags = cloud_res["new_signal"]["skill_tags"]
    assert {"order_block_mitigation", "tp1_breakeven", "mtf_regime_alignment"} <= set(c_tags.keys())
    assert c_tags["mtf_regime_alignment"]["regime_label"] == "INSUFFICIENT_DATA"
    assert c_tags["mtf_regime_alignment"]["h4_available"] is False

    # Local side: NOT blocked even with INSUFFICIENT_DATA MTF tag
    db_path = tmp_path / "local.db"
    database.init_db(db_path)
    monkeypatch.setenv("FEEDRADER_SIGNAL_JOURNAL_PATH", str(tmp_path / "ai_journal.csv"))
    monkeypatch.setattr(xauusd_analyzer, "fetch_mt5_bundle", lambda sym: bundle)
    monkeypatch.setattr(notifier, "dispatch_notification", lambda title, message, **kwargs: None)

    local_res = signal_tracker.run_signal_cycle(db_path=db_path, force=True, now_utc=london_utc)
    assert local_res["new_signal"] is not None
    l_tags = local_res["new_signal"]["skill_tags"]
    assert {"order_block_mitigation", "tp1_breakeven", "mtf_regime_alignment"} <= set(l_tags.keys())
    assert l_tags["mtf_regime_alignment"]["regime_label"] == "INSUFFICIENT_DATA"

    captured = capsys.readouterr().out
    assert "[Cloud AI][Skill:MTF]" in captured
    assert "[MT5 AI][Skill:MTF]" in captured
