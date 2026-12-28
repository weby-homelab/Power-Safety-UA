import asyncio

import pytest
import datetime
import json
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import app.light_service as ls
import app.schedule_reminders as sr

KYIV_TZ = ZoneInfo("Europe/Kyiv")


@pytest.fixture(autouse=True)
def _clean_unsaved():
    for v in sr._unsaved.values():
        v.clear()
    yield
    for v in sr._unsaved.values():
        v.clear()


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


def _run(now_ts, schedule_file, cfg, status="unknown", sent=None, pending=None):
    fake_state = {
        "status": status,
        "quiet_mode": "auto",
        "schedule_reminders_sent": dict(sent or {}),
        "schedule_reminder_messages": list(pending or []),
    }
    client_cls = MagicMock()
    client = client_cls.return_value
    client.send_message.return_value = 777
    client.delete_message.return_value = True
    with (
        patch("app.light_service.SCHEDULE_FILE", schedule_file),
        patch("app.light_service.get_config", return_value=cfg),
        patch("app.light_service.get_telegram_token", return_value="T"),
        patch("app.schedule_reminders._reminder_chat_id", return_value="-100"),
        patch.dict(ls.state, fake_state, clear=False),
        patch("app.light_service.save_state", new=AsyncMock(return_value=True)),
        patch("app.light_service.load_state", new=AsyncMock()),
        patch("app.schedule_reminders.TelegramClient", client_cls),
    ):
        msgs = asyncio.run(sr.check_schedule_reminders(now_ts))
        after = {
            "sent": dict(ls.state["schedule_reminders_sent"]),
            "pending": list(ls.state["schedule_reminder_messages"]),
        }
    return msgs, client, after


def test_outage_reminder_15_minutes_before(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    msgs, client, after = _run(_ts(13, 45), f, _cfg())
    assert msgs == ["Через 15 хв планове відключення\n🔦 14:00 — 21:00 (7 год)"]
    client.send_message.assert_called_once_with(msgs[0], silent=False)
    assert after["pending"] == [
        {"chat_id": "-100", "message_id": 777, "at": _ts(14, 0), "is_up": False}
    ]


def test_power_return_reminder(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]), _slots([(4, 8.5)]))
    msgs, _, _ = _run(_ts(20, 45), f, _cfg())
    assert msgs == ["Через 15 хв планове увімкнення світла\n💡 21:00 — 04:00 (7 год)"]


def test_no_reminder_outside_window(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    msgs, client, _ = _run(_ts(13, 44), f, _cfg())
    assert msgs == []
    client.send_message.assert_not_called()


def test_reminder_sent_only_once(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    _, _, after = _run(_ts(13, 45), f, _cfg())
    msgs, client, _ = _run(_ts(13, 46), f, _cfg(), sent=after["sent"])
    assert msgs == []
    client.send_message.assert_not_called()


def test_disabled_by_default(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    cfg = _cfg()
    del cfg["advanced"]["notifications"]["telegram_schedule_reminders"]
    msgs, client, _ = _run(_ts(13, 45), f, cfg)
    assert msgs == []
    client.send_message.assert_not_called()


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


def _pending(at, is_up=False):
    return [{"chat_id": "-100", "message_id": 555, "at": at, "is_up": is_up}]


def test_reminder_deleted_after_event(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    _, client, after = _run(_ts(14, 0), f, _cfg(), pending=_pending(_ts(14, 0)))
    client.delete_message.assert_called_once_with(555)
    assert after["pending"] == []


def test_reminder_kept_before_event(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    _, client, after = _run(
        _ts(13, 50),
        f,
        _cfg(),
        sent={"2026-12-20T14:00|down": _ts(14, 0)},
        pending=_pending(_ts(14, 0)),
    )
    client.delete_message.assert_not_called()
    client.send_message.assert_not_called()
    assert len(after["pending"]) == 1


def test_reminder_deleted_early_when_light_already_switched(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    _, client, after = _run(
        _ts(13, 52), f, _cfg(), status="down", pending=_pending(_ts(14, 0))
    )
    client.delete_message.assert_called_once_with(555)
    assert after["pending"] == []


def test_failed_delete_retried_then_dropped(tmp_path):
    # Retry window: still pending shortly after the event when delete fails.
    pending = _pending(_ts(14, 0))
    fake = MagicMock()
    fake.return_value.delete_message.return_value = False
    with patch("app.schedule_reminders.TelegramClient", fake):
        state = {"schedule_reminder_messages": list(pending), "status": "unknown"}
        with (
            patch.dict(ls.state, state, clear=False),
            patch("app.light_service.get_telegram_token", return_value="T"),
            patch("app.light_service.save_state", new=AsyncMock(return_value=True)),
            patch("app.light_service.load_state", new=AsyncMock()),
        ):
            asyncio.run(sr.cleanup_schedule_reminders(_ts(14, 5)))
            assert len(ls.state["schedule_reminder_messages"]) == 1
            asyncio.run(sr.cleanup_schedule_reminders(_ts(15, 1)))
            assert ls.state["schedule_reminder_messages"] == []


def test_autodelete_off_keeps_nothing_pending(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    cfg = _cfg()
    cfg["advanced"]["notifications"]["schedule_reminder_autodelete"] = False
    msgs, _, after = _run(_ts(13, 45), f, cfg)
    assert len(msgs) == 1
    assert after["pending"] == []


def test_failed_send_is_not_recorded(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    fake = MagicMock()
    fake.return_value.send_message.return_value = None
    state = {"status": "unknown", "quiet_mode": "auto"}
    with (
        patch("app.light_service.SCHEDULE_FILE", f),
        patch("app.light_service.get_config", return_value=_cfg()),
        patch("app.light_service.get_telegram_token", return_value="T"),
        patch("app.schedule_reminders._reminder_chat_id", return_value="-100"),
        patch.dict(
            ls.state,
            {**state, "schedule_reminders_sent": {}, "schedule_reminder_messages": []},
        ),
        patch("app.light_service.save_state", new=AsyncMock(return_value=True)),
        patch("app.light_service.load_state", new=AsyncMock()),
        patch("app.schedule_reminders.TelegramClient", fake),
    ):
        msgs = asyncio.run(sr.check_schedule_reminders(_ts(13, 45)))
        assert msgs == []
        assert ls.state["schedule_reminders_sent"] == {}
        # Next check retries it.
        fake.return_value.send_message.return_value = 42
        msgs = asyncio.run(sr.check_schedule_reminders(_ts(13, 46)))
        assert len(msgs) == 1
        assert "2026-12-20T14:00|down" in ls.state["schedule_reminders_sent"]


def test_failed_save_is_kept_and_retried(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    save = AsyncMock(return_value=False)
    client_cls = MagicMock()
    client_cls.return_value.send_message.return_value = 42

    async def reload_from_disk():
        # Simulates load_state() bringing back the last saved snapshot.
        ls.state["schedule_reminders_sent"] = {}
        ls.state["schedule_reminder_messages"] = []

    with (
        patch("app.light_service.SCHEDULE_FILE", f),
        patch("app.light_service.get_config", return_value=_cfg()),
        patch("app.light_service.get_telegram_token", return_value="T"),
        patch("app.schedule_reminders._reminder_chat_id", return_value="-100"),
        patch.dict(ls.state, {"status": "unknown", "quiet_mode": "auto"}),
        patch("app.light_service.save_state", new=save),
        patch(
            "app.light_service.load_state", new=AsyncMock(side_effect=reload_from_disk)
        ),
        patch("app.schedule_reminders.TelegramClient", client_cls),
    ):
        assert len(asyncio.run(sr.check_schedule_reminders(_ts(13, 45)))) == 1
        assert sr._has_unsaved()
        save.return_value = True
        # The reloaded (stale) state must not lead to a second reminder.
        assert asyncio.run(sr.check_schedule_reminders(_ts(13, 46))) == []
        assert client_cls.return_value.send_message.call_count == 1
        assert not sr._has_unsaved()
        assert ls.state["schedule_reminder_messages"][0]["message_id"] == 42


def test_duration_across_dst_switch():
    start = datetime.datetime(2026, 10, 25, 2, 0, tzinfo=KYIV_TZ)
    end = datetime.datetime(2026, 10, 25, 4, 0, tzinfo=KYIV_TZ)
    tr = {"is_up": False, "start": start, "end": end}
    with patch("app.light_service.get_config", return_value=_cfg()):
        msg = sr.format_schedule_reminder(tr, 15)
    assert msg.endswith("02:00 — 04:00 (3 год)")


def test_event_already_started_is_skipped_with_live_clock(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    times = iter([_ts(13, 50), _ts(13, 50), _ts(14, 0)])
    client_cls = MagicMock()
    with (
        patch("app.light_service.SCHEDULE_FILE", f),
        patch("app.light_service.get_config", return_value=_cfg()),
        patch("app.light_service.get_telegram_token", return_value="T"),
        patch("app.schedule_reminders._reminder_chat_id", return_value="-100"),
        patch.dict(
            ls.state,
            {
                "status": "unknown",
                "quiet_mode": "auto",
                "schedule_reminders_sent": {},
                "schedule_reminder_messages": [],
            },
        ),
        patch("app.light_service.save_state", new=AsyncMock(return_value=True)),
        patch("app.light_service.load_state", new=AsyncMock()),
        patch("app.schedule_reminders.TelegramClient", client_cls),
        patch("app.schedule_reminders.time.time", side_effect=lambda: next(times)),
    ):
        assert asyncio.run(sr.check_schedule_reminders()) == []
    client_cls.return_value.send_message.assert_not_called()


def test_night_hours_sent_silently(tmp_path):
    cases = [
        # (off_start_h, off_end_h, send_h, send_m, expected_silent)
        (21, 23, 20, 45, False),
        (21.5, 23, 21, 15, True),
        (3, 5, 2, 45, True),
        (7, 9, 6, 45, True),
        (7.5, 9, 7, 15, False),
    ]
    for start_h, end_h, send_h, send_m, expected_silent in cases:
        f = _write_schedule(tmp_path, _slots([(start_h, end_h)]))
        msgs, client, _ = _run(_ts(send_h, send_m), f, _cfg())
        assert len(msgs) == 1
        client.send_message.assert_called_once_with(msgs[0], silent=expected_silent)


def test_night_silent_can_be_disabled(tmp_path):
    f = _write_schedule(tmp_path, _slots([(3, 5)]))
    cfg = _cfg()
    cfg["advanced"]["notifications"]["schedule_reminder_night_silent"] = False
    msgs, client, _ = _run(_ts(2, 45), f, cfg)
    assert len(msgs) == 1
    client.send_message.assert_called_once_with(msgs[0], silent=False)


def test_permanent_delete_error_drops_immediately(tmp_path):
    pending = _pending(_ts(14, 0))
    from app.telegram_client import TelegramClient

    with (
        patch.object(
            TelegramClient,
            "_make_request",
            return_value=(False, "Bad Request: message to delete not found"),
        ),
        patch.dict(
            ls.state,
            {"schedule_reminder_messages": list(pending), "status": "unknown"},
            clear=False,
        ),
        patch("app.light_service.get_telegram_token", return_value="T"),
        patch("app.light_service.save_state", new=AsyncMock(return_value=True)),
        patch("app.light_service.load_state", new=AsyncMock()),
    ):
        removed = asyncio.run(sr.cleanup_schedule_reminders(_ts(14, 1)))
        assert removed == 1
        assert ls.state["schedule_reminder_messages"] == []


def test_custom_template_with_stray_braces_does_not_crash():
    cfg = _cfg()
    cfg["ui"]["text"]["reminder_down"] = "Через {minutes} хв {unknown} вимкнення"
    start = datetime.datetime(2026, 12, 20, 14, 0, tzinfo=KYIV_TZ)
    end = datetime.datetime(2026, 12, 20, 16, 0, tzinfo=KYIV_TZ)
    tr = {"is_up": False, "start": start, "end": end}
    with patch("app.light_service.get_config", return_value=cfg):
        msg = sr.format_schedule_reminder(tr, 15)
    assert msg == "Через 15 хв {unknown} вимкнення\n🔦 14:00 — 16:00 (2 год)"


def test_auto_quiet_status_skips_reminders(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    fake_state = {
        "status": "unknown",
        "quiet_mode": "auto",
        "quiet_status": "quiet",
        "schedule_reminders_sent": {},
        "schedule_reminder_messages": [],
    }
    client_cls = MagicMock()
    with (
        patch("app.light_service.SCHEDULE_FILE", f),
        patch("app.light_service.get_config", return_value=_cfg()),
        patch("app.light_service.get_telegram_token", return_value="T"),
        patch("app.schedule_reminders._reminder_chat_id", return_value="-100"),
        patch.dict(ls.state, fake_state, clear=False),
        patch("app.light_service.save_state", new=AsyncMock(return_value=True)),
        patch("app.light_service.load_state", new=AsyncMock()),
        patch("app.schedule_reminders.TelegramClient", client_cls),
    ):
        assert asyncio.run(sr.check_schedule_reminders(_ts(13, 45))) == []
    client_cls.return_value.send_message.assert_not_called()


def test_unsaved_sent_prevents_duplicate_even_if_state_reloaded_stale(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    key = "2026-12-20T14:00|down"
    sr._unsaved["sent"][key] = _ts(14, 0)
    save = AsyncMock(return_value=False)

    async def reload_stale():
        ls.state["schedule_reminders_sent"] = {}
        ls.state["schedule_reminder_messages"] = []

    client_cls = MagicMock()
    with (
        patch("app.light_service.SCHEDULE_FILE", f),
        patch("app.light_service.get_config", return_value=_cfg()),
        patch("app.light_service.get_telegram_token", return_value="T"),
        patch("app.schedule_reminders._reminder_chat_id", return_value="-100"),
        patch.dict(
            ls.state,
            {
                "status": "unknown",
                "quiet_mode": "auto",
                "quiet_status": "active",
                "schedule_reminders_sent": {},
                "schedule_reminder_messages": [],
            },
            clear=False,
        ),
        patch("app.light_service.save_state", new=save),
        patch("app.light_service.load_state", new=AsyncMock(side_effect=reload_stale)),
        patch("app.schedule_reminders.TelegramClient", client_cls),
    ):
        # _commit fails to persist, so reload leaves state empty, yet _unsaved blocks dup.
        msgs = asyncio.run(sr.check_schedule_reminders(_ts(13, 45)))
        assert msgs == []
    client_cls.return_value.send_message.assert_not_called()


def test_format_block_duration_clamps_negative():
    assert sr.format_block_duration(-1800) == "0 хв"
