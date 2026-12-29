from __future__ import annotations

from datetime import datetime, timezone

from scripts import cloud_reminder


def test_resolve_reminder_type_winter_est():
    # December 18, 2026 (Friday) -> NY is UTC-5 (EST)
    winter_ny_open = datetime(2026, 12, 18, 13, 20, tzinfo=timezone.utc)
    winter_fri_close = datetime(2026, 12, 18, 21, 0, tzinfo=timezone.utc)
    assert cloud_reminder.resolve_reminder_type("schedule", "20 13 * * 1-5", "", winter_ny_open) == "ny_open"
    assert cloud_reminder.resolve_reminder_type("schedule", "20 12 * * 1-5", "", winter_ny_open) is None
    assert cloud_reminder.resolve_reminder_type("schedule", "0 21 * * 5", "", winter_fri_close) == "friday_close"
    assert cloud_reminder.resolve_reminder_type("schedule", "0 20 * * 5", "", winter_fri_close) is None


def test_resolve_reminder_type_summer_edt():
    # July 17, 2026 (Friday) -> NY is UTC-4 (EDT)
    summer_ny_open = datetime(2026, 7, 17, 12, 20, tzinfo=timezone.utc)
    summer_fri_close = datetime(2026, 7, 17, 20, 0, tzinfo=timezone.utc)
    assert cloud_reminder.resolve_reminder_type("schedule", "20 12 * * 1-5", "", summer_ny_open) == "ny_open"
    assert cloud_reminder.resolve_reminder_type("schedule", "20 13 * * 1-5", "", summer_ny_open) is None
    assert cloud_reminder.resolve_reminder_type("schedule", "0 20 * * 5", "", summer_fri_close) == "friday_close"
    assert cloud_reminder.resolve_reminder_type("schedule", "0 21 * * 5", "", summer_fri_close) is None


def test_strict_time_window_blocks_off_hours():
    # 2026-12-21 22:02 UTC = 2026-12-22 01:02 Istanbul = 17:02 NY (MUST NOT send!)
    off_hour_utc = datetime(2026, 12, 21, 22, 2, tzinfo=timezone.utc)
    assert cloud_reminder.resolve_reminder_type("schedule", "20 13 * * 1-5", "", off_hour_utc) is None
    # Right inside NY 08:20 EST (13:20 UTC) -> allowed
    ok_winter = datetime(2026, 12, 22, 13, 20, tzinfo=timezone.utc)
    assert cloud_reminder.resolve_reminder_type("schedule", "20 13 * * 1-5", "", ok_winter) == "ny_open"
    # Too late (08:45 NY = 13:45 UTC) -> blocked
    late_winter = datetime(2026, 12, 22, 13, 45, tzinfo=timezone.utc)
    assert cloud_reminder.resolve_reminder_type("schedule", "20 13 * * 1-5", "", late_winter) is None
    # Friday 16:00 EST (21:00 UTC) -> allowed
    fri_ok = datetime(2026, 12, 25, 21, 0, tzinfo=timezone.utc)
    assert cloud_reminder.resolve_reminder_type("schedule", "0 21 * * 5", "", fri_ok) == "friday_close"
    # Wrong day (Thursday 16:00 EST) -> blocked
    thu_bad = datetime(2026, 12, 24, 21, 0, tzinfo=timezone.utc)
    assert cloud_reminder.resolve_reminder_type("schedule", "0 21 * * 5", "", thu_bad) is None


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
    assert "Cuma Kapanış" in sent["text"]


def test_send_telegram_timeout_and_invalid_json_raise_runtime_error(monkeypatch):
    import pytest

    def _raise_timeout(*args, **kwargs):
        raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(cloud_reminder.urllib.request, "urlopen", _raise_timeout)
    with pytest.raises(RuntimeError, match="zaman asimi"):
        cloud_reminder.send_telegram_message("dummy", "123", "hello")

    class _BadResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"not-json"

    monkeypatch.setattr(cloud_reminder.urllib.request, "urlopen", lambda *a, **kw: _BadResp())
    with pytest.raises(RuntimeError, match="gecersiz JSON"):
        cloud_reminder.send_telegram_message("dummy", "123", "hello")

