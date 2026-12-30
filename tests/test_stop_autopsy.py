from __future__ import annotations

import csv
import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend import database, stop_autopsy
from backend.main import app


def test_classify_trade_tags_covers_all_seven_tags():
    # Asia (06:00 UTC = 09:00 IST), disp 3.2 (>2.5), dur 15 (<=30), tight SL ($4 < $6),
    # BUY + H1 BULLISH, news_context non-empty
    t1 = {
        "created_at": "2026-12-28T06:00:00+00:00",
        "direction": "BUY",
        "entry": 3600.0,
        "sl": 3596.0,
        "displacement_ratio": 3.2,
        "duration_minutes": 15,
        "trigger_label": "M5 Likidite Alımı + H1 BULLISH",
        "news_context": "Core PCE (1sa önce)",
    }
    tags1 = set(stop_autopsy.classify_trade_tags(t1))
    assert tags1 == {
        "ASIA_LOW_LIQ",
        "EXCESSIVE_DISPLACEMENT",
        "FAST_WHIPSAW",
        "TIGHT_SL",
        "COUNTER_TREND_OR_REGIME_TRAP",
        "NEWS_VOLATILITY",
    }

    # NY (14:00 UTC = 17:00 IST), disp 1.9, dur 90, wide SL ($15 > $12),
    # SELL + H1 BULLISH (counter-trend), no news
    t2 = {
        "created_at": "2026-12-28T14:00:00+00:00",
        "direction": "SELL",
        "entry": 3600.0,
        "sl": 3615.0,
        "displacement_ratio": 1.9,
        "duration_minutes": 90,
        "trigger_label": "PDH Sweep + H1 BULLISH",
        "news_context": None,
    }
    tags2 = set(stop_autopsy.classify_trade_tags(t2))
    assert tags2 == {"WIDE_SL", "COUNTER_TREND_OR_REGIME_TRAP"}


def test_merge_dedup_counterfactual_and_reports(tmp_path):
    cloud_json = tmp_path / "cloud.json"
    db_path = tmp_path / "trades.db"
    csv_path = tmp_path / "local.csv"
    md_path = tmp_path / "report.md"
    json_path = tmp_path / "report.json"

    # Cloud: 1 TP (London SELL, +2R), 2 SL (Asia BUY disp 3.0, -1R each), 1 PENDING (ignored)
    cloud_data = [
        {
            "id": 1,
            "created_at": "2026-12-24T10:00:00+00:00",  # 13:00 IST (London)
            "direction": "SELL",
            "entry": 3600.0,
            "sl": 3608.0,
            "tp": 3584.0,
            "status": "TP_HIT",
            "pnl_r": 2.0,
            "pnl_usd": 1000.0,
            "duration_minutes": 60,
            "displacement_ratio": 1.8,
            "trigger_label": "H1 BEARISH",
        },
        {
            "id": 2,
            "created_at": "2026-12-24T05:00:00+00:00",  # 08:00 IST (Asia)
            "direction": "BUY",
            "entry": 3610.0,
            "sl": 3602.0,
            "tp": 3626.0,
            "status": "SL_HIT",
            "pnl_r": -1.0,
            "pnl_usd": -500.0,
            "duration_minutes": 20,
            "displacement_ratio": 3.5,
            "trigger_label": "H1 BULLISH",
        },
        {
            "id": 3,
            "created_at": "2026-12-25T05:00:00+00:00",  # 08:00 IST (Asia)
            "direction": "BUY",
            "entry": 3615.0,
            "sl": 3610.0,
            "tp": 3625.0,
            "status": "SL_HIT",
            "pnl_r": -1.0,
            "pnl_usd": -500.0,
            "duration_minutes": 10,
            "displacement_ratio": 3.0,
            "trigger_label": "H1 BULLISH",
        },
        {
            "id": 4,
            "created_at": "2026-12-25T12:00:00+00:00",
            "direction": "BUY",
            "entry": 3620.0,
            "sl": 3615.0,
            "tp": 3630.0,
            "status": "PENDING",
        },
    ]
    cloud_json.write_text(json.dumps(cloud_data), encoding="utf-8")

    # Local DB: 1 SL (Asia BUY -1R) + 1 shadow_signal
    database.init_db(db_path)
    s_local = database.create_ai_signal(
        {
            "created_at": "2026-12-26T04:00:00+00:00",  # 07:00 IST (Asia)
            "symbol": "XAUUSD",
            "direction": "BUY",
            "entry": 3605.0,
            "sl": 3590.0,  # WIDE_SL ($15)
            "tp": 3635.0,
            "risk_usd": 500.0,
            "lot": 0.33,
            "score": 90,
            "trigger_label": "H1 BULLISH",
            "displacement_ratio": 2.0,
        },
        db_path=db_path,
    )
    database.resolve_ai_signal(
        s_local["id"],
        status="SL_HIT",
        resolved_at="2026-12-26T05:00:00+00:00",
        close_price=3590.0,
        pnl_r=-1.0,
        pnl_usd=-500.0,
        duration_minutes=60,
        db_path=db_path,
    )
    database.create_shadow_signal(
        {
            "timestamp_utc": "2026-12-26T06:00:00+00:00",
            "source": "MT5",
            "direction": "BUY",
            "block_reason": "BLOCKED_NO_SWEEP",
            "entry_price": 3600.0,
            "sl_price": 3595.0,
            "tp_price": 3610.0,
        },
        db_path=db_path,
    )

    # Local CSV: 1 duplicate of DB row (must be deduplicated) + 1 unique TP (+2R)
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["id", "created_at", "symbol", "direction", "entry", "sl", "tp", "status", "pnl_r", "pnl_usd", "duration_minutes", "displacement_ratio", "news_context"],
        )
        writer.writeheader()
        writer.writerow({
            "id": 1,
            "created_at": "2026-12-26T04:00:00+00:00",
            "symbol": "XAUUSD",
            "direction": "BUY",
            "entry": 3605.0,
            "sl": 3590.0,
            "tp": 3635.0,
            "status": "SL_HIT",
            "pnl_r": -1.0,
            "pnl_usd": -500.0,
            "duration_minutes": 60,
            "displacement_ratio": 2.0,
            "news_context": "",
        })
        writer.writerow({
            "id": 2,
            "created_at": "2026-12-27T11:00:00+00:00",  # 14:00 IST (London)
            "symbol": "XAUUSD",
            "direction": "SELL",
            "entry": 3612.0,
            "sl": 3618.0,
            "tp": 3600.0,
            "status": "TP_HIT",
            "pnl_r": 2.0,
            "pnl_usd": 1000.0,
            "duration_minutes": 45,
            "displacement_ratio": 1.9,
            "news_context": "",
        })

    report = stop_autopsy.run_stop_autopsy(cloud_json_path=cloud_json, db_path=db_path, csv_path=csv_path)
    base = report["baseline"]
    # Merged closed = 3 cloud + 1 local DB + 1 unique local CSV = 5 (2 TP, 3 SL)
    assert base["closed_total"] == 5
    assert base["tp_hit"] == 2
    assert base["sl_hit"] == 3
    assert base["net_r"] == 1.0  # +2 +2 -1 -1 -1
    assert report["shadow_summary"]["total"] == 1

    tags = {t["tag"]: t for t in report["by_tag"]}
    asia = tags["ASIA_LOW_LIQ"]
    assert asia["count"] == 3
    assert asia["sl_share_pct"] == 100.0
    assert asia["tp_count"] == 0
    assert asia["net_r"] == -3.0
    assert asia["counterfactual_net_r"] == 4.0  # 1.0 - (-3.0)
    assert asia["counterfactual_delta_r"] == 3.0

    assert len(report["top_3_combinations"]) == 3
    md_file, json_file = stop_autopsy.write_reports(report, md_path=md_path, json_path=json_path)
    assert md_file.exists() and "ASIA_LOW_LIQ" in md_file.read_text(encoding="utf-8")
    assert json_file.exists() and json.loads(json_file.read_text(encoding="utf-8"))["baseline"]["closed_total"] == 5


def test_stop_autopsy_api_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("FEEDRADER_DB_PATH", str(tmp_path / "empty.db"))
    with TestClient(app) as client:
        r = client.get("/api/stop-autopsy")
        assert r.status_code == 200
        body = r.json()
        assert "baseline" in body
        assert "by_tag" in body
        assert "top_3_combinations" in body
        assert "shadow_summary" in body
