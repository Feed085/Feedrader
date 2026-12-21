from __future__ import annotations

from datetime import datetime, timezone

from scripts import cloud_reminder


def test_resolve_reminder_type_winter_est():
    # December -> NY is UTC-5 (EST)
    winter_utc = datetime(2026, 12, 18, 13, 20, tzinfo=timezone.utc)
    assert cloud_reminder.resolve_reminder_type("schedule", "20 13 * * 1-5", "", winter_utc) == "ny_open"
    assert cloud_reminder.resolve_reminder_type("schedule", "20 12 * * 1-5", "", winter_utc) is None
    assert cloud_reminder.resolve_reminder_type("schedule", "0 21 * * 5", "", winter_utc) == "friday_close"
    assert cloud_reminder.resolve_reminder_type("schedule", "0 20 * * 5", "", winter_utc) is None


def test_resolve_reminder_type_summer_edt():
    # July -> NY is UTC-4 (EDT)
    summer_utc = datetime(2026, 7, 17, 12, 20, tzinfo=timezone.utc)
    assert cloud_reminder.resolve_reminder_type("schedule", "20 12 * * 1-5", "", summer_utc) == "ny_open"
    assert cloud_reminder.resolve_reminder_type("schedule", "20 13 * * 1-5", "", summer_utc) is None
    assert cloud_reminder.resolve_reminder_type("schedule", "0 20 * * 5", "", summer_utc) == "friday_close"
    assert cloud_reminder.resolve_reminder_type("schedule", "0 21 * * 5", "", summer_utc) is None


def test_manual_dispatch_and_main_success(monkeypatch):
    sent = {}

    def fake_send(token: str, chat_id: str, text: str) -> dict:
        sent["token"] = token
        sent["chat_id"] = chat_id
        sent["text"] = text
        return {"ok": True}

    monkeypatch.setattr(cloud_reminder, "send_telegram_message", fake_send)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("REMINDER_TYPE", "friday_close")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "dummy-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456")

    rc = cloud_reminder.main()
    assert rc == 0
    assert sent["token"] == "dummy-token"
    assert sent["chat_id"] == "123456"
    assert "Cuma kapanış yaklaşıyor" in sent["text"]
