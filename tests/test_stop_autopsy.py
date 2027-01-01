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
        assert "skill_summary" in body


def test_summarize_skill_tags_and_markdown_section(tmp_path):
    # 1. Legacy-only (no skill_tags) -> clean empty state
    legacy_cloud = tmp_path / "legacy.json"
    legacy_cloud.write_text(
        json.dumps([
            {"id": 1, "created_at": "2026-12-28T10:00:00+00:00", "direction": "BUY", "entry": 3600, "sl": 3592, "tp": 3616, "status": "SL_HIT", "pnl_r": -1.0},
        ]),
        encoding="utf-8",
    )
    empty_report = stop_autopsy.run_stop_autopsy(
        cloud_json_path=legacy_cloud,
        db_path=tmp_path / "missing.db",
        csv_path=tmp_path / "missing.csv",
    )
    assert empty_report["skill_summary"]["tagged_total"] == 0
    assert empty_report["skill_summary"]["untagged_total"] == 1
    empty_md = stop_autopsy.render_markdown_report(empty_report)
    assert "## Gölge Skill Performans Özeti" in empty_md
    assert "Henüz gölge skill verisi birikmedi." in empty_md

    # 2. Mixed legacy + tagged TP_HIT / SL_HIT / EXPIRED records
    cloud_json = tmp_path / "tagged.json"
    cloud_json.write_text(
        json.dumps([
            # Legacy untagged (must be skipped cleanly)
            {"id": 1, "created_at": "2026-12-28T10:00:00+00:00", "direction": "BUY", "entry": 3600, "sl": 3592, "tp": 3616, "status": "SL_HIT", "pnl_r": -1.0},
            # Tagged TP_HIT: OB passed, TP1 simulated TP1_THEN_TP2, MTF FULL_ALIGNMENT (passed)
            {
                "id": 2,
                "created_at": "2026-12-29T10:00:00+00:00",
                "direction": "BUY",
                "entry": 3600,
                "sl": 3592,
                "tp": 3616,
                "status": "TP_HIT",
                "pnl_r": 2.0,
                "skill_tags": {
                    "order_block_mitigation": {"ob_found": True, "ob_passed": True},
                    "tp1_breakeven": {"outcome_tag": "TP1_THEN_TP2", "classic_r": 2.0, "shadow_r": 1.5, "delta_r": -0.5},
                    "mtf_regime_alignment": {"regime_label": "FULL_ALIGNMENT", "regime_passed": True},
                },
            },
            # Tagged SL_HIT: OB not found (passed=False), TP1 simulated TP1_THEN_BE, MTF COUNTER_TREND_TRAP (passed=False)
            {
                "id": 3,
                "created_at": "2026-12-29T12:00:00+00:00",
                "direction": "BUY",
                "entry": 3610,
                "sl": 3602,
                "tp": 3626,
                "status": "SL_HIT",
                "pnl_r": -1.0,
                "skill_tags": {
                    "order_block_mitigation": {"ob_found": False, "ob_passed": False},
                    "tp1_breakeven": {"outcome_tag": "TP1_THEN_BE", "classic_r": -1.0, "shadow_r": 0.5, "delta_r": 1.5},
                    "mtf_regime_alignment": {"regime_label": "COUNTER_TREND_TRAP", "regime_passed": False},
                },
            },
            # Tagged EXPIRED: OB found but unmitigated (passed=False), TP1 planned_only, MTF RANGE_OR_CHOP (passed=False)
            {
                "id": 4,
                "created_at": "2026-12-29T14:00:00+00:00",
                "direction": "SELL",
                "entry": 3620,
                "sl": 3628,
                "tp": 3604,
                "status": "EXPIRED",
                "pnl_r": 0.0,
                "skill_tags": {
                    "order_block_mitigation": {"ob_found": True, "ob_passed": False},
                    "tp1_breakeven": {"tp1_price": 3612.0, "be_sl_price": 3620.0, "tp2_price": 3604.0},
                    "mtf_regime_alignment": {"regime_label": "RANGE_OR_CHOP", "regime_passed": False},
                },
            },
        ]),
        encoding="utf-8",
    )

    report = stop_autopsy.run_stop_autopsy(
        cloud_json_path=cloud_json,
        db_path=tmp_path / "missing.db",
        csv_path=tmp_path / "missing.csv",
    )
    sk = report["skill_summary"]
    assert sk["tagged_total"] == 3
    assert sk["untagged_total"] == 1

    # OB assertions
    ob = sk["order_block_mitigation"]
    assert ob["total"] == 3
    assert ob["ob_passed_true"] == {"total": 1, "tp_hit": 1, "sl_hit": 0, "expired": 0, "win_rate": 100.0, "net_r": 2.0}
    assert ob["ob_passed_false"] == {"total": 2, "tp_hit": 0, "sl_hit": 1, "expired": 1, "win_rate": 0.0, "net_r": -1.0}
    assert ob["ob_not_found"] == {"total": 1, "tp_hit": 0, "sl_hit": 1, "expired": 0, "win_rate": 0.0, "net_r": -1.0}
    assert ob["all_net_r"] == 1.0
    assert ob["only_passed_delta_r"] == 1.0  # 2.0 - 1.0

    # TP1+BE assertions
    tp1 = sk["tp1_breakeven"]
    assert tp1["simulated_count"] == 2
    assert tp1["planned_only_count"] == 1
    assert tp1["outcome_counts"]["TP1_THEN_TP2"] == 1
    assert tp1["outcome_counts"]["TP1_THEN_BE"] == 1
    assert tp1["outcome_counts"]["SL_BEFORE_TP1"] == 0
    assert tp1["total_classic_r"] == 1.0  # 2.0 + (-1.0)
    assert tp1["total_shadow_r"] == 2.0   # 1.5 + 0.5
    assert tp1["delta_r"] == 1.0

    # MTF assertions
    mtf = sk["mtf_regime_alignment"]
    assert mtf["total"] == 3
    assert mtf["passed_true"] == {"total": 1, "tp_hit": 1, "sl_hit": 0, "expired": 0, "win_rate": 100.0, "net_r": 2.0}
    assert mtf["passed_false"] == {"total": 2, "tp_hit": 0, "sl_hit": 1, "expired": 1, "win_rate": 0.0, "net_r": -1.0}
    by_lbl = {r["regime_label"]: r for r in mtf["by_label"]}
    assert by_lbl["FULL_ALIGNMENT"]["tp_hit"] == 1
    assert by_lbl["COUNTER_TREND_TRAP"]["sl_hit"] == 1
    assert by_lbl["RANGE_OR_CHOP"]["expired"] == 1

    # Markdown output check
    md = stop_autopsy.render_markdown_report(report)
    assert "## Gölge Skill Performans Özeti" in md
    assert "order_block_mitigation" in md
    assert "tp1_breakeven" in md
    assert "mtf_regime_alignment" in md
    assert "planned_only_count" in md
    assert "FULL_ALIGNMENT" in md
    assert "COUNTER_TREND_TRAP" in md

