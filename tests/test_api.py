from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import app


def test_full_api_workflow(tmp_path, monkeypatch):
    db_file = tmp_path / "trades.db"
    ss_dir = tmp_path / "screenshots"
    monkeypatch.setenv("FEEDRADER_DB_PATH", str(db_file))
    monkeypatch.setenv("FEEDRADER_SCREENSHOTS_DIR", str(ss_dir))

    with TestClient(app) as client:
        # Health & status
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["app"] == "FeedRader"

        # Default reminders seeded (NY 08:20 + Friday Close)
        r_rem = client.get("/api/reminders")
        assert r_rem.status_code == 200
        reminders = r_rem.json()
        assert len(reminders) == 2
        assert any(r["timezone"] == "America/New_York" and r["hour"] == 8 and r["minute"] == 20 for r in reminders)

        # Seed demo data
        r_seed = client.post("/api/demo/seed")
        assert r_seed.status_code == 200
        assert r_seed.json()["seeded_count"] == 10

        # Dashboard
        r_dash = client.get("/api/dashboard")
        assert r_dash.status_code == 200
        dash = r_dash.json()
        assert dash["bem"]["trade_count"] == 10
        assert dash["bem"]["risk_violation_count"] >= 1
        assert len(dash["calendar"]["weeks"]) >= 4

        # Analytics
        r_ana = client.get("/api/analytics")
        assert r_ana.status_code == 200
        ana = r_ana.json()
        assert len(ana["by_weekday"]) == 7
        assert len(ana["by_session"]) == 3
        assert len(ana["by_symbol"]) >= 3
        assert len(ana["by_tag"]) >= 3
        assert len(ana["equity_curve"]) == 11

        # Pick a trade date from analytics equity curve
        sample_date = ana["equity_curve"][1]["date"]
        r_day = client.get(f"/api/day/{sample_date}")
        assert r_day.status_code == 200
        day_data = r_day.json()
        assert day_data["trade_count"] >= 1
        trade_id = day_data["trades"][0]["id"]

        # Update daily note & trade journal
        r_put_day = client.put(
            f"/api/day/{sample_date}",
            json={"note": "Test gün notu", "tags": ["#PlanaSadık"]},
        )
        assert r_put_day.status_code == 200
        assert r_put_day.json()["note"] == "Test gün notu"

        r_put_trade = client.put(
            f"/api/trades/{trade_id}",
            json={"notes": "Temiz giriş", "tags": ["#PlanaSadık", "#NYSession"], "risk_amount": 42.5, "rr_ratio": 2.5},
        )
        assert r_put_trade.status_code == 200
        assert r_put_trade.json()["rr_ratio"] == 2.5

        # Upload screenshot to data/screenshots/YYYY-MM/
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        r_upload = client.post(
            "/api/screenshots",
            data={"trade_id": str(trade_id), "date": sample_date},
            files={"file": ("chart.png", png_bytes, "image/png")},
        )
        assert r_upload.status_code == 200
        ss_resp = r_upload.json()
        assert ss_resp["file_path"].startswith(f"screenshots/{sample_date[:7]}/")
        saved_disk_path = ss_dir / ss_resp["file_path"].replace("screenshots/", "")
        assert Path(saved_disk_path).exists()

        # Verify screenshot is served statically
        r_img = client.get(ss_resp["url"])
        assert r_img.status_code == 200
        assert r_img.content == png_bytes

        # Delete screenshot
        r_del_ss = client.delete(f"/api/screenshots/{ss_resp['id']}")
        assert r_del_ss.status_code == 200
        assert not Path(saved_disk_path).exists()

        # Update settings
        r_set = client.put("/api/settings", json={"profit_target": 500.0})
        assert r_set.status_code == 200
        assert r_set.json()["profit_target"] == 500.0

        # Create & delete reminder
        r_new_rem = client.post(
            "/api/reminders",
            json={
                "name": "London Prep",
                "message": "Londra açılışına 15 dk!",
                "cron_days": "mon-fri",
                "hour": 7,
                "minute": 45,
                "timezone": "Europe/London",
            },
        )
        assert r_new_rem.status_code == 200
        rem_id = r_new_rem.json()["id"]
        assert client.delete(f"/api/reminders/{rem_id}").status_code == 200

        # Clear demo data
        r_clear = client.delete("/api/demo/clear")
        assert r_clear.status_code == 200
        assert r_clear.json()["deleted_trades"] == 10
