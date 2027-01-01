from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend import database, news_calendar, notifier, signal_tracker, xauusd_analyzer
from backend.skills.order_block_mitigation import evaluate_order_block_mitigation
from scripts import cloud_xauusd_bot


def _candles(specs: list[tuple[float, float, float, float]], start: datetime | None = None, step_min: int = 5) -> list[dict]:
    base = start or datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    return [
        {
            "time": (base + timedelta(minutes=i * step_min)).isoformat(),
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(cl),
            "tick_volume": 100,
        }
        for i, (o, h, l, cl) in enumerate(specs)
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


def test_bullish_ob_mitigation_and_mean_threshold():
    # 3 small baseline candles (body 1.0), 1 bearish OB candle (range 100..104, MT=102),
    # 1 strong bullish impulse (body 6.0 >= 1.5 * avg), 1 retest down to 101.5 (below MT 102, above distal 100)
    m5 = _candles([
        (100.0, 101.5, 99.5, 101.0),
        (101.0, 102.5, 100.5, 102.0),
        (102.0, 103.5, 101.5, 103.0),
        (103.0, 104.0, 100.0, 101.0),  # Bearish OB: proximal=104, distal=100, MT=102
        (101.0, 108.0, 100.8, 107.0),  # Bullish impulse (body=6.0)
        (107.0, 107.2, 101.5, 105.0),  # Retest into Mean Threshold without breaking distal
    ])
    res = evaluate_order_block_mitigation({"direction": "BUY", "entry": 105.5}, candles_m5=m5)
    assert res["ob_found"] is True
    assert res["ob_timeframe"] == "M5"
    assert res["ob_direction"] == "BUY"
    assert res["ob_proximal"] == 104.0
    assert res["ob_distal"] == 100.0
    assert res["ob_mean_threshold"] == 102.0
    assert res["ob_mitigated"] is True
    assert res["ob_mitigation_depth"] == "mean_threshold"
    assert res["ob_invalidated"] is False
    assert res["ob_passed"] is True


def test_bearish_ob_proximal_vs_mean_threshold_and_unmitigated():
    # Bullish OB candle range 200..206 -> proximal=200 (low), distal=206 (high), MT=203
    base = [
        (202.0, 203.0, 201.0, 201.0),
        (201.0, 202.0, 200.0, 200.0),
        (200.0, 201.0, 199.0, 199.0),
        (201.0, 206.0, 200.0, 205.0),  # Bullish OB for SELL
        (205.0, 205.2, 196.0, 197.0),  # Bearish impulse (body=8.0)
    ]

    # Case 1: unmitigated (price stays below proximal 200)
    unmit = _candles(base + [(197.0, 199.5, 195.0, 196.0)])
    r_unmit = evaluate_order_block_mitigation({"direction": "SELL", "entry": 196.0}, candles_m5=unmit)
    assert r_unmit["ob_found"] is True
    assert r_unmit["ob_proximal"] == 200.0
    assert r_unmit["ob_distal"] == 206.0
    assert r_unmit["ob_mean_threshold"] == 203.0
    assert r_unmit["ob_mitigated"] is False
    assert r_unmit["ob_passed"] is False

    # Case 2: proximal-only touch (high=201.0 >= 200.0, < 203.0)
    prox = _candles(base + [(197.0, 201.0, 196.0, 198.0)])
    r_prox = evaluate_order_block_mitigation({"direction": "SELL", "entry": 198.0}, candles_m5=prox)
    assert r_prox["ob_mitigated"] is True
    assert r_prox["ob_mitigation_depth"] == "proximal"
    assert r_prox["ob_passed"] is True

    # Case 3: invalidated (close=207.0 > distal 206.0)
    inv = _candles(base + [(197.0, 208.0, 196.5, 207.0)])
    r_inv = evaluate_order_block_mitigation({"direction": "SELL", "entry": 207.0}, candles_m5=inv)
    assert r_inv["ob_found"] is True
    assert r_inv["ob_invalidated"] is True
    assert r_inv["ob_passed"] is False


def test_missing_insufficient_and_malformed_data_never_crash():
    for args in (
        (None, None, None),
        ({"direction": "BUY"}, None, None),
        ({"direction": "BUY"}, [], []),
        ({"direction": "BUY"}, [{"open": 1, "high": 2, "low": 0.5, "close": 1.5}], None),
        ({"direction": "HOLD"}, _candles([(1, 2, 0.5, 1.5)] * 6), None),
        ({"direction": "BUY"}, [{"open": "bad", "high": None, "low": 1, "close": 2}] * 10, None),
    ):
        cand, m5, m15 = args
        res = evaluate_order_block_mitigation(cand, candles_m5=m5, candles_m15=m15)
        assert res["ob_found"] is False
        assert res["ob_passed"] is False
        assert res["ob_proximal"] is None
        assert res["ob_distal"] is None
        assert res["ob_mean_threshold"] is None


def test_m15_fallback_when_m5_insufficient():
    m15 = _candles([
        (300.0, 301.0, 299.0, 301.0),
        (301.0, 302.0, 300.0, 302.0),
        (302.0, 303.0, 301.0, 303.0),
        (303.0, 304.0, 300.0, 301.0),  # Bullish OB: 300..304, MT=302
        (301.0, 309.0, 300.8, 308.0),  # Impulse
        (308.0, 308.5, 302.0, 306.0),  # Retest at MT
    ], step_min=15)
    res = evaluate_order_block_mitigation({"direction": "BUY", "entry": 306.0}, candles_m5=[], candles_m15=m15)
    assert res["ob_found"] is True
    assert res["ob_timeframe"] == "M15"
    assert res["ob_mean_threshold"] == 302.0
    assert res["ob_passed"] is True


def test_shadow_integration_never_blocks_cloud_or_local(tmp_path, monkeypatch, capsys):
    london_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)  # 13:00 IST
    # Only 1 candle -> OB skill returns ob_found=False, ob_passed=False
    one_candle = _candles([(3600.0, 3601.0, 3599.0, 3600.0)], start=london_utc)
    bundle = {"M5": one_candle, "M15": one_candle, "H1": one_candle}
    ok_news = {"news_window_blocked": False, "news_blackout": False, "news_status": "ok", "news_context": None}

    monkeypatch.setattr(news_calendar, "check_news_calendar", lambda **kwargs: ok_news)
    monkeypatch.setattr(
        xauusd_analyzer,
        "analyze_structure",
        lambda *args, **kwargs: _approved_analysis(price=3600.0, direction="BUY"),
    )

    # Cloud side: NOT blocked even though OB passed=False
    cloud_sent: list[str] = []
    cloud_res = cloud_xauusd_bot.run_cloud_cycle(
        bundle=bundle,
        json_path=tmp_path / "cloud.json",
        csv_path=tmp_path / "cloud.csv",
        now_utc=london_utc,
        notify_fn=cloud_sent.append,
        force_market_open=True,
    )
    assert cloud_res["new_signal"] is not None
    assert cloud_res["skill_tags"]["order_block_mitigation"]["ob_found"] is False
    assert cloud_res["skill_tags"]["order_block_mitigation"]["ob_passed"] is False
    assert len(cloud_sent) == 1

    # Local side: NOT blocked even though OB passed=False
    db_path = tmp_path / "local.db"
    database.init_db(db_path)
    monkeypatch.setenv("FEEDRADER_SIGNAL_JOURNAL_PATH", str(tmp_path / "ai_journal.csv"))
    monkeypatch.setattr(xauusd_analyzer, "fetch_mt5_bundle", lambda sym: bundle)
    local_sent: list[str] = []
    monkeypatch.setattr(notifier, "dispatch_notification", lambda title, message, **kwargs: local_sent.append(title))

    local_res = signal_tracker.run_signal_cycle(db_path=db_path, force=True, now_utc=london_utc)
    assert local_res["new_signal"] is not None
    assert local_res["new_signal"]["skill_tags"]["order_block_mitigation"]["ob_found"] is False
    assert local_res["new_signal"]["skill_tags"]["order_block_mitigation"]["ob_passed"] is False
    assert len(local_sent) == 1

    captured = capsys.readouterr().out
    assert "[Cloud AI][Skill:OB]" in captured
    assert "[MT5 AI][Skill:OB]" in captured
