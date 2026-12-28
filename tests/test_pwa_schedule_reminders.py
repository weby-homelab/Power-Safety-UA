import asyncio
import datetime
import hashlib
import json
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from pywebpush import WebPushException

import app.light_service as ls
import app.push_service as ps
import app.schedule_reminders as sr
from app.main import app

KYIV_TZ = ZoneInfo("Europe/Kyiv")
DAY = "2026-12-20"
NEXT_DAY = "2026-12-21"


@pytest.fixture(autouse=True)
def _clean_unsaved():
    for v in sr._unsaved.values():
        v.clear()
    yield
    for v in sr._unsaved.values():
        v.clear()


def _slots(off_ranges):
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
    path.write_text(json.dumps({"github": {"GPV1.1": days}}), encoding="utf-8")
    return str(path)


def _ts(hour, minute, day=20):
    return datetime.datetime(2026, 12, day, hour, minute, tzinfo=KYIV_TZ).timestamp()


def _sub(endpoint, **prefs):
    base_prefs = {
        "schedule_reminders": True,
        "reminder_minutes": 15,
        "night_policy": "silent",
    }
    base_prefs.update(prefs)
    return {
        "endpoint": endpoint,
        "keys": {"p256dh": "k1", "auth": "a1"},
        "prefs": base_prefs,
    }


def _cfg(tg_enabled=False):
    return {
        "advanced": {
            "notifications": {
                "telegram_schedule_reminders": tg_enabled,
                "schedule_reminder_minutes": 15,
            },
            "data_sources": {"priority": "github"},
        },
        "ui": {"text": {}},
    }


# --- push_service tests ---


def test_normalize_push_prefs_defaults_and_clamping():
    assert ps.normalize_push_prefs(None) == ps.DEFAULT_PUSH_PREFS
    assert ps.normalize_push_prefs(
        {
            "schedule_reminders": "true",
            "reminder_minutes": 999,
            "night_policy": "always",
        }
    ) == {
        "schedule_reminders": True,
        "reminder_minutes": 180,
        "night_policy": "always",
    }
    assert ps.normalize_push_prefs(
        {
            "schedule_reminders": "false",
            "reminder_minutes": 0,
            "night_policy": "invalid",
        }
    ) == {
        "schedule_reminders": False,
        "reminder_minutes": 1,
        "night_policy": "silent",
    }


def test_save_and_update_subscription_prefs(tmp_path):
    subs_file = str(tmp_path / "push_subscriptions.json")
    lock_file = str(tmp_path / "push_subscriptions.lock")
    ep = "https://fcm.googleapis.com/fcm/send/device-1"
    with (
        patch.object(ps, "SUBSCRIPTIONS_FILE", subs_file),
        patch.object(ps, "SUBSCRIPTIONS_LOCK_FILE", lock_file),
    ):
        saved = ps.save_subscription(
            {"endpoint": ep, "keys": {"p256dh": "p", "auth": "a"}}
        )
        assert saved == ps.DEFAULT_PUSH_PREFS

        # Re-subscribing without prefs preserves existing prefs.
        ps.update_subscription_prefs(
            ep,
            {
                "schedule_reminders": True,
                "reminder_minutes": 30,
                "night_policy": "always",
            },
        )
        preserved = ps.save_subscription(
            {"endpoint": ep, "keys": {"p256dh": "p2", "auth": "a2"}}
        )
        assert preserved == {
            "schedule_reminders": True,
            "reminder_minutes": 30,
            "night_policy": "always",
        }

        # Updating missing endpoint returns None.
        assert (
            ps.update_subscription_prefs("https://example.com/missing", preserved)
            is None
        )

        loaded = ps.get_subscriptions()
        assert len(loaded) == 1
        assert loaded[0]["keys"] == {"p256dh": "p2", "auth": "a2"}


def test_send_push_to_subscription_strips_prefs_and_respects_silent():
    sub = _sub("https://fcm.googleapis.com/fcm/send/abc", night_policy="always")
    with (
        patch.object(ps, "VAPID_PRIVATE_KEY", "priv"),
        patch.object(ps, "VAPID_PUBLIC_KEY", "pub"),
        patch("app.push_service.webpush") as mock_wp,
    ):
        ok, expired = ps.send_push_to_subscription(
            sub, "Title", "Body", silent=True, tag="t1", vibrate=[100, 50, 100]
        )
        assert (ok, expired) == (True, False)
        kwargs = mock_wp.call_args.kwargs
        assert "prefs" not in kwargs["subscription_info"]
        payload = json.loads(kwargs["data"])
        assert payload["silent"] is True
        assert "vibrate" not in payload
        assert payload["tag"] == "t1"

        ok, expired = ps.send_push_to_subscription(
            sub, "Title", "Body", silent=False, tag="t2", vibrate=[250, 100, 250]
        )
        assert (ok, expired) == (True, False)
        payload2 = json.loads(mock_wp.call_args.kwargs["data"])
        assert payload2["silent"] is False
        assert payload2["vibrate"] == [250, 100, 250]


def test_send_push_to_subscription_detects_410_expired():
    sub = _sub("https://fcm.googleapis.com/fcm/send/dead")
    resp = MagicMock()
    resp.status_code = 410
    exc = WebPushException("Gone", response=resp)
    with (
        patch.object(ps, "VAPID_PRIVATE_KEY", "priv"),
        patch.object(ps, "VAPID_PUBLIC_KEY", "pub"),
        patch("app.push_service.webpush", side_effect=exc),
    ):
        assert ps.send_push_to_subscription(sub, "T", "B") == (False, True)


# --- API endpoint tests ---


def test_push_api_subscribe_preferences_unsubscribe_and_ssrf(tmp_path):
    subs_file = str(tmp_path / "push_subscriptions.json")
    lock_file = str(tmp_path / "push_subscriptions.lock")
    ep = "https://fcm.googleapis.com/fcm/send/api-device-1"
    client = TestClient(app)

    with (
        patch.object(ps, "SUBSCRIPTIONS_FILE", subs_file),
        patch.object(ps, "SUBSCRIPTIONS_LOCK_FILE", lock_file),
    ):
        # Reject insecure / loopback endpoints
        for bad_ep in (
            "http://fcm.googleapis.com/fcm/send/x",
            "https://127.0.0.1/push",
            "https://localhost/push",
            "https://10.0.0.1/push",
        ):
            r = client.post(
                "/api/push/subscribe",
                json={"subscription": {"endpoint": bad_ep, "keys": {"auth": "a"}}},
            )
            assert r.status_code == 422

        # Subscribe with prefs
        r = client.post(
            "/api/push/subscribe",
            json={
                "subscription": {"endpoint": ep, "keys": {"p256dh": "k", "auth": "a"}},
                "prefs": {
                    "schedule_reminders": True,
                    "reminder_minutes": 30,
                    "night_policy": "always",
                },
            },
        )
        assert r.status_code == 200
        assert r.json()["prefs"] == {
            "schedule_reminders": True,
            "reminder_minutes": 30,
            "night_policy": "always",
        }

        # Update prefs (valid)
        r = client.post(
            "/api/push/preferences",
            json={
                "endpoint": ep,
                "prefs": {
                    "schedule_reminders": True,
                    "reminder_minutes": 10,
                    "night_policy": "off",
                },
            },
        )
        assert r.status_code == 200
        assert r.json()["prefs"]["reminder_minutes"] == 10
        assert r.json()["prefs"]["night_policy"] == "off"

        # Update prefs (invalid policy / minutes)
        r = client.post(
            "/api/push/preferences",
            json={
                "endpoint": ep,
                "prefs": {"night_policy": "loud", "reminder_minutes": 15},
            },
        )
        assert r.status_code == 422

        # Update prefs (unknown endpoint -> 404)
        r = client.post(
            "/api/push/preferences",
            json={
                "endpoint": "https://fcm.googleapis.com/fcm/send/unknown",
                "prefs": {"schedule_reminders": True},
            },
        )
        assert r.status_code == 404

        # Unsubscribe
        r = client.post("/api/push/unsubscribe", json={"endpoint": ep})
        assert r.status_code == 200
        assert ps.get_subscriptions() == []


# --- worker tests ---


def test_pwa_reminders_decoupled_from_telegram_and_quiet_mode(tmp_path):
    f = _write_schedule(tmp_path, _slots([(14, 21)]))
    ep = "https://fcm.googleapis.com/fcm/send/duty-1"
    subs = [_sub(ep, reminder_minutes=15, night_policy="silent")]
    send_mock = MagicMock(return_value=(True, False))

    with (
        patch("app.light_service.SCHEDULE_FILE", f),
        patch("app.light_service.get_config", return_value=_cfg(tg_enabled=False)),
        patch("app.schedule_reminders.get_subscriptions", return_value=subs),
        patch("app.schedule_reminders.send_push_to_subscription", send_mock),
        patch.dict(
            ls.state,
            {
                "status": "unknown",
                "quiet_mode": "forced_on",
                "quiet_status": "quiet",
                "schedule_reminders_sent": {},
                "schedule_reminder_messages": [],
                "pwa_schedule_reminders_sent": {},
            },
            clear=False,
        ),
        patch("app.light_service.save_state", new=AsyncMock(return_value=True)),
        patch("app.light_service.load_state", new=AsyncMock()),
    ):
        # Telegram is disabled AND forced quiet mode is on, yet PWA still fires.
        msgs = asyncio.run(sr.check_schedule_reminders(_ts(13, 45)))
        assert msgs == []
        assert send_mock.call_count == 1
        ep_hash = hashlib.sha256(ep.encode("utf-8")).hexdigest()[:12]
        keys = list(ls.state["pwa_schedule_reminders_sent"].keys())
        assert keys == [f"{ep_hash}|2026-12-20T14:00|down"]
        assert ep not in keys[0]

        # Re-run 1 minute later: deduplicated.
        asyncio.run(sr.check_schedule_reminders(_ts(13, 46)))
        assert send_mock.call_count == 1


def test_pwa_individual_lead_minutes_and_night_policies(tmp_path):
    f = _write_schedule(tmp_path, _slots([(3, 5)]))
    sub_always = _sub(
        "https://fcm.googleapis.com/fcm/send/always",
        reminder_minutes=15,
        night_policy="always",
    )
    sub_silent = _sub(
        "https://fcm.googleapis.com/fcm/send/silent",
        reminder_minutes=15,
        night_policy="silent",
    )
    sub_off = _sub(
        "https://fcm.googleapis.com/fcm/send/off",
        reminder_minutes=30,
        night_policy="off",
    )
    sub_30m = _sub(
        "https://fcm.googleapis.com/fcm/send/30m",
        reminder_minutes=30,
        night_policy="silent",
    )
    calls = []

    def fake_send(sub, title, body, url="/", silent=False, tag="", vibrate=None):
        calls.append((sub["endpoint"], silent, vibrate))
        return True, False

    with (
        patch("app.light_service.SCHEDULE_FILE", f),
        patch(
            "app.schedule_reminders.get_subscriptions",
            return_value=[sub_always, sub_silent, sub_off, sub_30m],
        ),
        patch(
            "app.schedule_reminders.send_push_to_subscription", side_effect=fake_send
        ),
        patch.dict(
            ls.state,
            {"status": "unknown", "pwa_schedule_reminders_sent": {}},
            clear=False,
        ),
        patch("app.light_service.save_state", new=AsyncMock(return_value=True)),
        patch("app.light_service.load_state", new=AsyncMock()),
    ):
        # At 02:30 (30 min before 03:00): only sub_30m fires (sub_off skipped at night).
        sent = asyncio.run(sr.check_pwa_schedule_reminders(lambda: _ts(2, 30)))
        assert sent == 1
        assert calls == [(sub_30m["endpoint"], True, None)]

        # At 02:45 (15 min before 03:00): always (loud + vibrate) and silent fire.
        calls.clear()
        sent = asyncio.run(sr.check_pwa_schedule_reminders(lambda: _ts(2, 45)))
        assert sent == 2
        assert (sub_always["endpoint"], False, [250, 100, 250, 100, 250]) in calls
        assert (sub_silent["endpoint"], True, None) in calls


def test_pwa_skips_emergency_and_cleans_expired_subscriptions(tmp_path):
    f_emerg = _write_schedule(tmp_path, _slots([(14, 21)]), status="emergency")
    dead_ep = "https://fcm.googleapis.com/fcm/send/expired-1"
    subs = [_sub(dead_ep, reminder_minutes=15)]
    remove_mock = MagicMock(return_value=1)

    with (
        patch("app.light_service.SCHEDULE_FILE", f_emerg),
        patch("app.schedule_reminders.get_subscriptions", return_value=subs),
        patch("app.schedule_reminders.remove_subscriptions", remove_mock),
        patch("app.schedule_reminders.send_push_to_subscription") as mock_send,
        patch.dict(ls.state, {"status": "unknown", "pwa_schedule_reminders_sent": {}}),
    ):
        assert asyncio.run(sr.check_pwa_schedule_reminders(lambda: _ts(13, 45))) == 0
        mock_send.assert_not_called()

    f_norm = _write_schedule(tmp_path, _slots([(14, 21)]))
    with (
        patch("app.light_service.SCHEDULE_FILE", f_norm),
        patch("app.schedule_reminders.get_subscriptions", return_value=subs),
        patch("app.schedule_reminders.remove_subscriptions", remove_mock),
        patch(
            "app.schedule_reminders.send_push_to_subscription",
            return_value=(False, True),
        ),
        patch.dict(ls.state, {"status": "unknown", "pwa_schedule_reminders_sent": {}}),
        patch("app.light_service.save_state", new=AsyncMock(return_value=True)),
        patch("app.light_service.load_state", new=AsyncMock()),
    ):
        assert asyncio.run(sr.check_pwa_schedule_reminders(lambda: _ts(13, 45))) == 0
        remove_mock.assert_called_once_with({dead_ep})
