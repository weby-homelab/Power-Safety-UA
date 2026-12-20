import asyncio
import datetime
import json
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import app.light_service as ls

KYIV_TZ = ZoneInfo("Europe/Kyiv")
DAY = "2026-12-20"
NEXT_DAY = "2026-12-21"


def _slots(off_ranges):
    """48 half-hour slots, False inside [start_h, end_h) ranges."""
    slots = [True] * 48
    for start_h, end_h in off_ranges:
        for i in range(int(start_h * 2), int(end_h * 2)):
            slots[i] = False
    return slots


def _write_schedule(tmp_path, today, tomorrow=None, status="normal"):
    days = {DAY: {"slots": today, "status": status}}
    if tomorrow is not None:
        days[NEXT_DAY] = {"slots": tomorrow, "status": "normal"}
    path = tmp_path / "last_schedules.json"
    path.write_text(json.dumps({"github": {"GPV1.1": days}}))
    return str(path)


def _cfg(enabled=True, minutes=15):
    return {
        "advanced": {
            "notifications": {
                "telegram_schedule_reminders": enabled,
                "schedule_reminder_minutes": minutes,
            },
            "data_sources": {"priority": "github"},
        },
        "ui": {"text": {}},
    }


def _ts(hour, minute, day=20):
    return datetime.datetime(2026, 12, day, hour, minute, tzinfo=KYIV_TZ).timestamp()


def _run(now_ts, schedule_file, cfg, status="unknown", sent=None):
    fake_state = {
        "status": status,
        "quiet_mode": "auto",
        "schedule_reminders_sent": dict(sent or {}),
    }
    send = patch("app.light_service.send_telegram")
    with (
        patch("app.light_service.SCHEDULE_FILE", schedule_file),
        patch("app.light_service.get_config", return_value=cfg),
        patch.dict(ls.state, fake_state, clear=False),
        patch("app.light_service.save_state", new=AsyncMock()),
        send as send_mock,
    ):
        msgs = asyncio.run(ls.check_schedule_reminders(now_ts))
        sent_after = dict(ls.state["schedule_reminders_sent"])
    return msgs, send_mock, sent_after


def test_outage_reminder_15_minutes_before(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    msgs, send, _ = _run(_ts(13, 45), f, _cfg())
    assert msgs == ["Через 15 хв планове відключення\n🔦 14:00 — 21:00 (7 год)"]
    send.assert_called_once_with(msgs[0])


def test_power_return_reminder(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]), _slots([(4, 8.5)]))
    msgs, _, _ = _run(_ts(20, 45), f, _cfg())
    assert msgs == ["Через 15 хв планове увімкнення світла\n💡 21:00 — 04:00 (7 год)"]


def test_no_reminder_outside_window(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    msgs, send, _ = _run(_ts(13, 44), f, _cfg())
    assert msgs == []
    send.assert_not_called()


def test_reminder_sent_only_once(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    _, _, sent = _run(_ts(13, 45), f, _cfg())
    msgs, send, _ = _run(_ts(13, 46), f, _cfg(), sent=sent)
    assert msgs == []
    send.assert_not_called()


def test_disabled_by_default(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    cfg = _cfg()
    del cfg["advanced"]["notifications"]["telegram_schedule_reminders"]
    msgs, send, _ = _run(_ts(13, 45), f, cfg)
    assert msgs == []
    send.assert_not_called()


def test_skip_when_light_already_off(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    msgs, _, _ = _run(_ts(13, 50), f, _cfg(), status="down")
    assert msgs == []


def test_custom_lead_and_half_hour_block(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 16.5)]))
    msgs, _, _ = _run(_ts(13, 30), f, _cfg(minutes=30))
    assert msgs == ["Через 30 хв планове відключення\n🔦 14:00 — 16:30 (2 год 30 хв)"]


def test_unknown_end_when_tomorrow_missing(tmp_path):
    f = _write_schedule(tmp_path, _slots([(22, 24)]))
    msgs, _, _ = _run(_ts(21, 50), f, _cfg())
    assert msgs == ["Через 10 хв планове відключення\n🔦 з 22:00"]


def test_emergency_schedule_is_ignored(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]), status="emergency")
    msgs, _, _ = _run(_ts(13, 45), f, _cfg())
    assert msgs == []
