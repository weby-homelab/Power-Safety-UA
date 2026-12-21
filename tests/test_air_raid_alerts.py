import datetime
import inspect
import json
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import requests

from app.light_service import (
    _last_typed_alert_events,
    _typed_alert_history_sync_types,
    format_air_raid_clear_message,
    format_air_raid_start_message,
    format_level_names,
    get_air_raid_alert,
    parse_alert_states,
    parse_typed_alerts,
)
from app.reports.common import (
    get_alert_color,
    get_alert_intervals,
    sort_alert_intervals_for_render,
)
from app.reports.visual import ALERT_CRITICAL, ALERT_WARNING
from app.reports.daily import generate_chart as generate_daily_chart
from app.reports.daily import build_report_caption
from app.reports.weekly import (
    generate_weekly_chart,
    get_weekly_alerts_breakdown,
)


KYIV_TZ = ZoneInfo("Europe/Kyiv")
YELLOW_ALERT_COLOR = ALERT_WARNING
RED_ALERT_COLOR = ALERT_CRITICAL


def _timestamp(hour, minute=0):
    return datetime.datetime(2026, 4, 6, hour, minute, tzinfo=KYIV_TZ).timestamp()


def test_parse_typed_alerts_maps_yellow_warning_level():
    records = [
        {
            "n": "🟡 Київ",
            "m": "Жовтий рівень тривоги. Прямуйте в укриття!",
        }
    ]

    result = parse_typed_alerts(records)

    assert result["type"] == "yellow"
    assert result["types"] == ["yellow"]
    assert result["city"] is True
    assert result["region"] is False


def test_parse_typed_alerts_prioritizes_red_immediate_danger():
    records = [
        {
            "n": "🟡 Київ",
            "m": "Жовтий рівень тривоги. Прямуйте в укриття!",
        },
        {
            "n": "🔴 Київ",
            "m": "Червоний рівень тривоги. Прямуйте в укриття!",
        },
    ]

    result = parse_typed_alerts(records)

    assert result["type"] == "red"
    assert result["types"] == ["yellow", "red"]
    assert result["city"] is True


def test_parse_typed_alerts_uav_threat_with_yellow_level_is_yellow():
    records = [
        {
            "luid": 31,
            "m": "Загроза застосування БПЛА. Перейдіть в укриття!",
            "at": 3,
        },
        {
            "luid": 31,
            "m": "Жовтий рівень тривоги. Прямуйте в укриття!",
        },
    ]
    result = parse_typed_alerts(records)
    assert result["type"] == "yellow"
    assert result["types"] == ["yellow"]
    assert result["status"] == "warning"
    assert result["city"] is True


def test_parse_typed_alerts_standalone_uav_threat_is_yellow():
    records = [
        {
            "luid": 31,
            "m": "Загроза застосування БПЛА. Перейдіть в укриття!",
            "at": 3,
        }
    ]
    result = parse_typed_alerts(records)
    assert result["type"] == "yellow"
    assert result["types"] == ["yellow"]
    assert result["status"] == "warning"
    assert result["city"] is True


def test_parse_typed_alerts_recognizes_emoji_only_red_and_rejects_bad_schema():
    assert parse_typed_alerts([{"n": "🔴 Київ"}])["type"] == "red"
    assert parse_typed_alerts([{"unexpected": "payload"}]) is None


def test_parse_alert_states_uses_red_for_legacy_official_alerts():
    result = parse_alert_states(
        {"Київська область": {"enabled": True}, "м. Київ": {"enabled": True}},
        "enabled",
    )

    assert result["city"] is True
    assert result["region"] is True
    assert result["status"] == "active"
    assert result["type"] == "red"
    assert result["types"] == ["red"]
    assert result["location"] == "м. Київ"


def test_get_air_raid_alert_returns_level_from_typed_api():
    response = Mock(status_code=200)
    response.json.return_value = {
        "alerts": [
            {
                "n": "🟡 Київ",
                "m": "Жовтий рівень тривоги. Прямуйте в укриття!",
            }
        ]
    }

    with patch("app.light_service.requests.get", return_value=response):
        result = get_air_raid_alert()

    assert result["type"] == "yellow"
    assert result["status"] == "warning"
    assert result["location"] == "м. Київ"


def test_get_air_raid_alert_falls_back_to_jaam_on_typed_api_failure():
    jaam_response = Mock(status_code=200)
    jaam_response.json.return_value = {
        "states": {
            "м. Київ": {"enabled": False},
            "Київська область": {"enabled": False},
        }
    }

    def mock_get(url, *args, **kwargs):
        if "alerts.in.ua" in url:
            raise requests.exceptions.ConnectionError("Connection failed")
        if "jaam.net.ua" in url:
            return jaam_response
        raise requests.exceptions.ConnectionError("Other API failed")

    with patch("app.light_service.requests.get", side_effect=mock_get):
        result = get_air_raid_alert()

    assert result["type"] == "clear"
    assert result["status"] == "clear"
    assert result["location"] == "Тривоги немає"


def test_get_air_raid_alert_falls_through_on_invalid_typed_schema():
    bad_typed_response = Mock(status_code=200)
    bad_typed_response.json.return_value = {"alerts": [{"unrecognized": "data"}]}

    jaam_response = Mock(status_code=200)
    jaam_response.json.return_value = {
        "states": {
            "м. Київ": {"enabled": True},
            "Київська область": {"enabled": False},
        }
    }

    def mock_get(url, *args, **kwargs):
        if "alerts.in.ua" in url:
            return bad_typed_response
        if "jaam.net.ua" in url:
            return jaam_response
        raise requests.exceptions.ConnectionError("Other API failed")

    with patch("app.light_service.requests.get", side_effect=mock_get):
        result = get_air_raid_alert()

    assert result["type"] == "red"
    assert result["status"] == "active"
    assert result["location"] == "м. Київ"


def test_format_level_names():
    assert format_level_names({"yellow"}) == "жовтий рівень"
    assert format_level_names({"red"}) == "червоний рівень"
    assert format_level_names({"yellow", "red"}) in (
        "жовтий рівень, червоний рівень",
        "червоний рівень, жовтий рівень",
    )
    assert format_level_names(set()) == ""


def test_get_alert_intervals_preserves_city_and_region_types(tmp_path):
    log_path = Path(tmp_path) / "air_raid_log.json"
    log_path.write_text(
        json.dumps(
            [
                {"timestamp": _timestamp(1), "event": "active", "alert_type": "yellow"},
                {"timestamp": _timestamp(2), "event": "active", "alert_type": "red"},
                {"timestamp": _timestamp(3), "event": "clear", "alert_type": "red"},
                {"timestamp": _timestamp(4), "event": "clear", "alert_type": "yellow"},
            ]
        ),
        encoding="utf-8",
    )

    intervals = get_alert_intervals(datetime.date(2026, 4, 6), str(tmp_path))

    assert [
        (start.hour, end.hour, alert_type) for start, end, alert_type in intervals
    ] == [
        (1, 4, "yellow"),
        (2, 3, "red"),
    ]


def test_get_alert_intervals_maps_legacy_events_to_city(tmp_path):
    log_path = Path(tmp_path) / "air_raid_log.json"
    log_path.write_text(
        json.dumps(
            [
                {"timestamp": _timestamp(5), "event": "active"},
                {"timestamp": _timestamp(6), "event": "clear"},
            ]
        ),
        encoding="utf-8",
    )

    intervals = get_alert_intervals(datetime.date(2026, 4, 6), str(tmp_path))

    assert len(intervals) == 1
    assert intervals[0][2] == "red"


def test_daily_and_weekly_chart_palettes_use_alert_levels():
    assert get_alert_color("yellow") == YELLOW_ALERT_COLOR
    assert get_alert_color("red") == RED_ALERT_COLOR
    assert "get_alert_color" in generate_daily_chart.__code__.co_names
    assert "get_alert_color" in generate_weekly_chart.__code__.co_names


def test_red_alert_interval_renders_after_yellow_overlap():
    start = datetime.datetime(2026, 4, 6, 1, tzinfo=KYIV_TZ)
    end = start + datetime.timedelta(hours=2)

    ordered = sort_alert_intervals_for_render(
        [
            (start, end, "red"),
            (start, end, "yellow"),
        ]
    )

    assert [interval[2] for interval in ordered] == ["yellow", "red"]


def test_alert_bars_keep_the_full_strip_geometry():
    daily_source = inspect.getsource(generate_daily_chart)
    weekly_source = inspect.getsource(generate_weekly_chart)

    assert "(alert_y, alert_h)" in daily_source
    assert "(y_pos - 0.18, WEEKLY_MAIN_STRIP_HEIGHT)" in weekly_source
    assert "alert_lanes" not in daily_source
    assert "alert_lanes" not in weekly_source


def test_telegram_alert_messages_include_level():
    red_message = format_air_raid_start_message("red", "12:00", "м. Київ")
    clear_message = format_air_raid_clear_message({"red", "yellow"}, "13:00")

    assert "ЧЕРВОНИЙ РІВЕНЬ НЕБЕЗПЕКИ" in red_message
    assert "🚨" in red_message
    assert "🔴 🚨" not in red_message
    assert "🛡️" in clear_message
    assert "✅ 🛡️" not in clear_message
    assert "жовтий рівень" in clear_message
    assert "червоний рівень" in clear_message


@patch("app.light_service.send_telegram")
@patch("app.light_service.save_state", return_value=True)
@patch("app.light_service.StorageUtils.save_json_async", return_value=True)
def test_alert_downgrade_from_red_to_yellow_message(
    mock_save_log, mock_save_state, mock_send_tg
):
    import asyncio
    from app.light_service import _alerts_loop_iteration, state

    initial_state = {
        "alert_status": "active",
        "alert_type": "red",
        "alert_types": ["red", "yellow"],
        "alert_start_time": datetime.datetime.now(KYIV_TZ).timestamp() - 1800,
    }
    state.update(initial_state)

    async def mock_load_json(path, default=None):
        if "state" in path:
            return dict(initial_state)
        if "air_raid_log" in path:
            return [
                {"event": "active", "alert_type": "yellow"},
                {"event": "active", "alert_type": "red"},
            ]
        return default

    yellow_only_alert = {
        "city": True,
        "region": False,
        "status": "warning",
        "type": "yellow",
        "types": ["yellow"],
        "location": "м. Київ",
    }

    with patch(
        "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
    ):
        with patch(
            "app.light_service.get_air_raid_alert", return_value=yellow_only_alert
        ):
            with patch("app.light_service.load_state", return_value=None):
                with patch(
                    "app.light_service.get_config",
                    return_value={
                        "advanced": {
                            "notifications": {"telegram_air_raid_alerts": True}
                        }
                    },
                ):
                    asyncio.run(_alerts_loop_iteration())

    mock_send_tg.assert_called_once()
    sent_msg = mock_send_tg.call_args[0][0]
    assert "ВІДБІЙ ТРИВОГИ (червоний рівень)" in sent_msg
    assert "🛡️" in sent_msg
    assert "⚠️" in sent_msg
    assert "🟡 ⚠️" not in sent_msg
    assert "Залишається жовтий рівень попередження" in sent_msg
    assert state["alert_type"] == "yellow"
    assert state["alert_types"] == ["yellow"]


def test_legacy_alert_events_do_not_suppress_typed_red_transition():
    last_events = _last_typed_alert_events(
        [
            {"timestamp": _timestamp(1), "event": "active"},
            {"timestamp": _timestamp(2), "event": "clear"},
            {"timestamp": _timestamp(3), "event": "active", "alert_type": "yellow"},
        ]
    )

    assert last_events == {"yellow": "active"}


def test_history_sync_repairs_missing_red_for_live_red_state():
    assert _typed_alert_history_sync_types({"yellow", "red"}, {"yellow": "active"}) == {
        "red"
    }


def test_daily_and_weekly_summaries_include_alert_levels(tmp_path):
    (Path(tmp_path) / "air_raid_log.json").write_text(
        json.dumps(
            [
                {"timestamp": _timestamp(1), "event": "active", "alert_type": "yellow"},
                {"timestamp": _timestamp(2), "event": "active", "alert_type": "red"},
                {"timestamp": _timestamp(3), "event": "clear", "alert_type": "red"},
                {"timestamp": _timestamp(4), "event": "clear", "alert_type": "yellow"},
            ]
        ),
        encoding="utf-8",
    )

    with patch("app.reports.daily.DATA_DIR", str(tmp_path)):
        caption, *_ = build_report_caption(
            datetime.date(2026, 4, 6),
            3600,
            0,
            [],
            datetime.datetime(2026, 4, 7, tzinfo=KYIV_TZ),
        )
    with patch("app.reports.weekly.DATA_DIR", str(tmp_path)):
        breakdown = get_weekly_alerts_breakdown(
            datetime.date(2026, 4, 6), datetime.date(2026, 4, 6)
        )

    assert "Жовтий" in caption
    assert "Червоний" in caption
    assert breakdown["yellow"]["count"] == 1
    assert breakdown["red"]["count"] == 1


def test_dashboard_contains_typed_alert_card_states():
    template = (Path(__file__).parents[1] / "templates" / "index.html").read_text(
        encoding="utf-8"
    )

    assert "alert-red" in template
    assert "alert-yellow" in template
    assert "alertRed" in template
    assert "alertYellow" in template


def test_parse_typed_alerts_rejects_stale_ghost_records():
    fixed_now = 1788950000.0  # reference epoch
    fixed_now_s = int(fixed_now - 1640000000)

    stale_records = [
        {
            "n": "🔴 Київ",
            "m": "Червоний рівень тривоги. Прямуйте в укриття!",
            "s": fixed_now_s - (24 * 3600),  # 24 hours old
        },
        {
            "n": "🟡 Київ",
            "m": "Жовтий рівень тривоги. Прямуйте в укриття!",
            "s": fixed_now_s - (40 * 3600),  # 40 hours old
        },
    ]

    result = parse_typed_alerts(stale_records, current_time=fixed_now)

    assert result["type"] == "clear"
    assert result["status"] == "clear"
    assert result["city"] is False
    assert result["region"] is False
    assert result["location"] == "Тривоги немає"


def test_parse_typed_alerts_accepts_fresh_timestamped_records():
    fixed_now = 1788950000.0
    fixed_now_s = int(fixed_now - 1640000000)

    fresh_records = [
        {
            "n": "🔴 Київ",
            "m": "Червоний рівень тривоги. Прямуйте в укриття!",
            "s": fixed_now_s - 300,  # 5 minutes old
        }
    ]

    result = parse_typed_alerts(fresh_records, current_time=fixed_now)

    assert result["type"] == "red"
    assert result["status"] == "active"
    assert result["city"] is True
    assert result["location"] == "м. Київ"


def test_parse_alert_states_supports_kyiv_without_prefix():
    jaam_states = {
        "Київ": {"enabled": True},
        "Київська область": {"enabled": False},
    }

    result = parse_alert_states(jaam_states, "enabled")

    assert result["city"] is True
    assert result["region"] is False
    assert result["status"] == "active"
    assert result["type"] == "red"
    assert result["location"] == "м. Київ"


def test_get_air_raid_alert_cross_checks_jaam_when_typed_clear():
    # Typed API has only stale alerts (effectively clear)
    fixed_now = 1788950000.0
    fixed_now_s = int(fixed_now - 1640000000)

    typed_resp = Mock(status_code=200)
    typed_resp.json.return_value = {
        "alerts": [
            {
                "n": "🔴 Київ",
                "m": "Червоний рівень тривоги",
                "s": fixed_now_s - (40 * 3600),  # stale
            }
        ]
    }

    jaam_resp = Mock(status_code=200)
    jaam_resp.json.return_value = {
        "states": {
            "Київ": {"enabled": True},
            "Київська область": {"enabled": False},
        }
    }

    def mock_get(url, *args, **kwargs):
        if "alerts.in.ua" in url:
            return typed_resp
        if "jaam.net.ua" in url:
            return jaam_resp
        raise requests.exceptions.ConnectionError("Mocked failure")

    with (
        patch("app.light_service.requests.get", side_effect=mock_get),
        patch("time.time", return_value=fixed_now),
    ):
        result = get_air_raid_alert()

    assert result["city"] is True
    assert result["status"] == "active"
    assert result["type"] == "red"
    assert result["location"] == "м. Київ"


def test_parse_typed_alerts_rejects_finished_record():
    fixed_now = 1788950000.0
    fixed_now_s = int(fixed_now - 1640000000)
    records = [
        {
            "luid": 31,
            "m": "Загроза застосування БПЛА. Перейдіть в укриття!",
            "s": fixed_now_s - 100,
            "f": fixed_now_s - 10,  # finished
        }
    ]
    result = parse_typed_alerts(records, current_time=fixed_now)
    assert result["type"] == "clear"
    assert result["status"] == "clear"
    assert result["city"] is False


def test_parse_typed_alerts_transient_uav_notice_expires_after_20_minutes():
    fixed_now = 1788950000.0
    fixed_now_s = int(fixed_now - 1640000000)
    records = [
        {
            "luid": 31,
            "m": "Загроза застосування БПЛА. Перейдіть в укриття!",
            "at": 3,
            "s": fixed_now_s - (25 * 60),  # 25 minutes old (> 20 min TTL)
        }
    ]
    result = parse_typed_alerts(records, current_time=fixed_now)
    assert result["type"] == "clear"
    assert result["status"] == "clear"
    assert result["city"] is False


def test_parse_typed_alerts_transient_uav_notice_active_within_20_minutes():
    fixed_now = 1788950000.0
    fixed_now_s = int(fixed_now - 1640000000)
    records = [
        {
            "luid": 31,
            "m": "Загроза застосування БПЛА. Перейдіть в укриття!",
            "at": 3,
            "s": fixed_now_s - (10 * 60),  # 10 minutes old (< 20 min TTL)
        }
    ]
    result = parse_typed_alerts(records, current_time=fixed_now)
    assert result["type"] == "yellow"
    assert result["status"] == "warning"
    assert result["city"] is True


def test_parse_typed_alerts_explicit_yellow_alert_lasts_up_to_12_hours():
    fixed_now = 1788950000.0
    fixed_now_s = int(fixed_now - 1640000000)
    records = [
        {
            "luid": 31,
            "m": "Жовтий рівень тривоги. Прямуйте в укриття!",
            "s": fixed_now_s - (2 * 3600),  # 2 hours old (explicit alert up to 12h)
        }
    ]
    result = parse_typed_alerts(records, current_time=fixed_now)
    assert result["type"] == "yellow"
    assert result["status"] == "warning"
    assert result["city"] is True


def test_get_air_raid_alert_upgrades_yellow_to_red_on_jaam_siren():
    fixed_now = 1788950000.0
    fixed_now_s = int(fixed_now - 1640000000)

    typed_resp = Mock(status_code=200)
    typed_resp.json.return_value = {
        "alerts": [
            {
                "luid": 31,
                "m": "Загроза застосування БПЛА. Перейдіть в укриття!",
                "s": fixed_now_s - 100,
            }
        ]
    }

    jaam_resp = Mock(status_code=200)
    jaam_resp.json.return_value = {
        "states": {
            "Київ": {"enabled": True},
            "Київська область": {"enabled": False},
        }
    }

    def mock_get(url, *args, **kwargs):
        if "alerts.in.ua" in url:
            return typed_resp
        if "jaam.net.ua" in url:
            return jaam_resp
        raise requests.exceptions.ConnectionError("Mocked failure")

    with (
        patch("app.light_service.requests.get", side_effect=mock_get),
        patch("time.time", return_value=fixed_now),
    ):
        result = get_air_raid_alert()

    assert result["city"] is True
    assert result["type"] == "red"
    assert result["status"] == "active"


def test_parse_typed_alerts_ignores_region_only_red_and_yellow():
    records = [
        {
            "n": "🔴 Київська область",
            "m": "Червоний рівень тривоги. Прямуйте в укриття!",
        },
        {
            "n": "🟡 Київська область",
            "m": "Жовтий рівень тривоги.",
        },
    ]

    result = parse_typed_alerts(records)

    assert result["city"] is False
    assert result["region"] is True
    assert result["status"] == "clear"
    assert result["type"] == "clear"
    assert result["types"] == []
    assert result["location"] == "Тривоги немає"


def test_parse_alert_states_ignores_region_only_alert():
    jaam_states = {
        "м. Київ": {"enabled": False},
        "Київська область": {"enabled": True},
    }

    result = parse_alert_states(jaam_states, "enabled")

    assert result["city"] is False
    assert result["region"] is True
    assert result["status"] == "clear"
    assert result["type"] == "clear"
    assert result["types"] == []
    assert result["location"] == "Тривоги немає"


def test_get_air_raid_alert_ignores_jaam_when_only_region_active():
    typed_resp = Mock(status_code=200)
    typed_resp.json.return_value = {"alerts": []}

    jaam_resp = Mock(status_code=200)
    jaam_resp.json.return_value = {
        "states": {
            "м. Київ": {"enabled": False},
            "Київська область": {"enabled": True},
        }
    }

    def mock_get(url, *args, **kwargs):
        if "alerts.in.ua" in url:
            return typed_resp
        if "jaam.net.ua" in url:
            return jaam_resp
        raise requests.exceptions.ConnectionError("Mocked failure")

    with patch("app.light_service.requests.get", side_effect=mock_get):
        result = get_air_raid_alert()

    assert result["city"] is False
    assert result["region"] is False
    assert result["status"] == "clear"
    assert result["type"] == "clear"
    assert result["types"] == []
    assert result["location"] == "Тривоги немає"


@patch("app.light_service.send_telegram")
@patch("app.light_service.save_state", return_value=True)
@patch("app.light_service.StorageUtils.save_json_async", return_value=True)
def test_alerts_loop_does_not_notify_telegram_on_region_only_alert(
    mock_save_log, mock_save_state, mock_send_tg
):
    import asyncio
    from app.light_service import _alerts_loop_iteration, state

    initial_state = {
        "alert_status": "clear",
        "alert_type": "clear",
        "alert_types": [],
    }
    state.update(initial_state)

    async def mock_load_json(path, default=None):
        if "state" in path:
            return dict(initial_state)
        return []

    region_only_alert = {
        "city": False,
        "region": True,
        "status": "clear",
        "type": "clear",
        "types": [],
        "location": "Тривоги немає",
    }

    with patch(
        "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
    ):
        with patch(
            "app.light_service.get_air_raid_alert", return_value=region_only_alert
        ):
            with patch("app.light_service.load_state", return_value=None):
                with patch(
                    "app.light_service.get_config",
                    return_value={
                        "advanced": {
                            "notifications": {"telegram_air_raid_alerts": True}
                        }
                    },
                ):
                    asyncio.run(_alerts_loop_iteration())

    mock_send_tg.assert_not_called()
    assert state["alert_status"] == "clear"
    assert state["alert_type"] == "clear"
    assert state["alert_types"] == []


def test_alert_duration_yellow_then_red_then_red_clear_uses_red_start():
    import asyncio
    from app.light_service import _alerts_loop_iteration, state

    t_yellow = datetime.datetime(2026, 4, 6, 9, 10, tzinfo=KYIV_TZ).timestamp()
    t_red = datetime.datetime(2026, 4, 6, 9, 45, tzinfo=KYIV_TZ).timestamp()
    t_clear_red = datetime.datetime(2026, 4, 6, 11, 10, tzinfo=KYIV_TZ).timestamp()

    class FakeDateTime(datetime.datetime):
        _mock_now = None

        @classmethod
        def now(cls, tz=None):
            return cls._mock_now or super().now(tz=tz)

    state.clear()
    state.update(
        {
            "status": "up",
            "last_seen": t_yellow,
            "alert_status": "clear",
            "alert_type": "clear",
            "alert_types": [],
            "alert_start_times": {},
        }
    )

    captured_messages = []

    async def mock_load_json(path, default=None):
        if "state" in path:
            return dict(state)
        return []

    # 1. Yellow active
    FakeDateTime._mock_now = datetime.datetime.fromtimestamp(t_yellow, tz=KYIV_TZ)
    with (
        patch(
            "app.light_service.get_air_raid_alert",
            return_value={
                "city": True,
                "type": "yellow",
                "types": ["yellow"],
                "location": "Київ",
            },
        ),
        patch("app.light_service.datetime.datetime", FakeDateTime),
        patch(
            "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
        ),
        patch("app.light_service.StorageUtils.save_json_async", return_value=True),
        patch("app.light_service.save_state", return_value=True),
        patch(
            "app.light_service.send_telegram",
            side_effect=lambda msg: captured_messages.append(msg),
        ),
        patch("app.light_service.load_state", return_value=None),
        patch(
            "app.light_service.get_config",
            return_value={
                "advanced": {"notifications": {"telegram_air_raid_alerts": True}}
            },
        ),
    ):
        asyncio.run(_alerts_loop_iteration())

    assert state["alert_start_times"]["yellow"] == t_yellow
    assert "red" not in state["alert_start_times"]

    # 2. Red starts at 09:45
    FakeDateTime._mock_now = datetime.datetime.fromtimestamp(t_red, tz=KYIV_TZ)
    with (
        patch(
            "app.light_service.get_air_raid_alert",
            return_value={
                "city": True,
                "type": "red",
                "types": ["yellow", "red"],
                "location": "Київ",
            },
        ),
        patch("app.light_service.datetime.datetime", FakeDateTime),
        patch(
            "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
        ),
        patch("app.light_service.StorageUtils.save_json_async", return_value=True),
        patch("app.light_service.save_state", return_value=True),
        patch(
            "app.light_service.send_telegram",
            side_effect=lambda msg: captured_messages.append(msg),
        ),
        patch("app.light_service.load_state", return_value=None),
        patch(
            "app.light_service.get_config",
            return_value={
                "advanced": {"notifications": {"telegram_air_raid_alerts": True}}
            },
        ),
    ):
        asyncio.run(_alerts_loop_iteration())

    assert state["alert_start_times"]["yellow"] == t_yellow
    assert state["alert_start_times"]["red"] == t_red

    # 3. Red clears at 11:10 (Yellow remains)
    FakeDateTime._mock_now = datetime.datetime.fromtimestamp(t_clear_red, tz=KYIV_TZ)
    with (
        patch(
            "app.light_service.get_air_raid_alert",
            return_value={
                "city": True,
                "type": "yellow",
                "types": ["yellow"],
                "location": "Київ",
            },
        ),
        patch("app.light_service.datetime.datetime", FakeDateTime),
        patch(
            "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
        ),
        patch("app.light_service.StorageUtils.save_json_async", return_value=True),
        patch("app.light_service.save_state", return_value=True),
        patch(
            "app.light_service.send_telegram",
            side_effect=lambda msg: captured_messages.append(msg),
        ),
        patch("app.light_service.load_state", return_value=None),
        patch(
            "app.light_service.get_config",
            return_value={
                "advanced": {"notifications": {"telegram_air_raid_alerts": True}}
            },
        ),
    ):
        asyncio.run(_alerts_loop_iteration())

    last_msg = captured_messages[-1]
    assert "ВІДБІЙ ТРИВОГИ (червоний рівень)" in last_msg
    assert "1 год 25 хв" in last_msg
    assert "2 год" not in last_msg
    assert state["alert_start_times"]["yellow"] == t_yellow
    assert "red" not in state["alert_start_times"]


def test_simultaneous_level_clear_formats_independent_durations():
    import asyncio
    from app.light_service import _alerts_loop_iteration, state

    t_yellow = datetime.datetime(2026, 4, 6, 9, 10, tzinfo=KYIV_TZ).timestamp()
    t_red = datetime.datetime(2026, 4, 6, 9, 45, tzinfo=KYIV_TZ).timestamp()
    t_clear_both = datetime.datetime(2026, 4, 6, 11, 10, tzinfo=KYIV_TZ).timestamp()

    class FakeDateTime(datetime.datetime):
        _mock_now = None

        @classmethod
        def now(cls, tz=None):
            return cls._mock_now or super().now(tz=tz)

    state.clear()
    state.update(
        {
            "status": "up",
            "alert_status": "active",
            "alert_type": "red",
            "alert_types": ["yellow", "red"],
            "alert_start_times": {"yellow": t_yellow, "red": t_red},
        }
    )

    captured_messages = []

    async def mock_load_json(path, default=None):
        if "state" in path:
            return dict(state)
        return []

    FakeDateTime._mock_now = datetime.datetime.fromtimestamp(t_clear_both, tz=KYIV_TZ)
    with (
        patch(
            "app.light_service.get_air_raid_alert",
            return_value={
                "city": False,
                "type": "clear",
                "types": [],
                "location": "Тривоги немає",
            },
        ),
        patch("app.light_service.datetime.datetime", FakeDateTime),
        patch(
            "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
        ),
        patch("app.light_service.StorageUtils.save_json_async", return_value=True),
        patch("app.light_service.save_state", return_value=True),
        patch(
            "app.light_service.send_telegram",
            side_effect=lambda msg: captured_messages.append(msg),
        ),
        patch("app.light_service.load_state", return_value=None),
        patch(
            "app.light_service.get_config",
            return_value={
                "advanced": {"notifications": {"telegram_air_raid_alerts": True}}
            },
        ),
    ):
        asyncio.run(_alerts_loop_iteration())

    last_msg = captured_messages[-1]
    assert "ВІДБІЙ ТРИВОГИ" in last_msg
    assert "жовтий рівень — тривала 2 год 0 хв" in last_msg
    assert "червоний рівень — тривала 1 год 25 хв" in last_msg


def test_recovery_from_typed_log_and_ambiguous_legacy_state():
    from app.light_service import _get_or_recover_alert_start_time

    # 1. Recover from air_raid_log
    log_data = [
        {"event": "active", "alert_type": "yellow", "timestamp": 1000.0},
        {"event": "active", "alert_type": "red", "timestamp": 2000.0},
    ]
    st = {}
    assert _get_or_recover_alert_start_time("red", st, log_data) == 2000.0
    assert _get_or_recover_alert_start_time("yellow", st, log_data) == 1000.0

    # 2. Ambiguous legacy state yields None (unknown)
    st_ambiguous = {
        "alert_start_time": 1500.0,
        "alert_types": ["yellow", "red"],
    }
    assert _get_or_recover_alert_start_time("red", st_ambiguous, []) is None
    assert _get_or_recover_alert_start_time("yellow", st_ambiguous, []) is None

    # 3. Unambiguous legacy state yields start time
    st_single = {
        "alert_start_time": 1800.0,
        "alert_types": ["red"],
    }
    assert _get_or_recover_alert_start_time("red", st_single, []) == 1800.0
    assert _get_or_recover_alert_start_time("yellow", st_single, []) is None


def test_merged_alert_duration_no_double_counting_with_overlap():
    from app.reports.common import merged_alert_duration, summarize_alert_intervals

    start_yellow = datetime.datetime(2026, 4, 6, 9, 10, tzinfo=KYIV_TZ)
    start_red = datetime.datetime(2026, 4, 6, 9, 45, tzinfo=KYIV_TZ)
    end_both = datetime.datetime(2026, 4, 6, 11, 10, tzinfo=KYIV_TZ)

    intervals = [
        (start_yellow, end_both, "yellow"),
        (start_red, end_both, "red"),
    ]

    # Merged duration: 09:10 to 11:10 = 2 hours (7200 sec)
    total_sec = merged_alert_duration(intervals)
    assert total_sec == 7200.0

    # Individual breakdown: Yellow = 7200s, Red = 5100s (overlap exists)
    summary = summarize_alert_intervals(intervals)
    assert summary["yellow"]["duration_sec"] == 7200.0
    assert summary["red"]["duration_sec"] == 5100.0


def test_alerts_loop_iteration_suppressed_in_quiet_mode():
    import asyncio
    from app.light_service import _alerts_loop_iteration, state

    class FakeDateTime(datetime.datetime):
        _mock_now = None

        @classmethod
        def now(cls, tz=None):
            return cls._mock_now or super().now(tz=tz)

    now_ts = 1775000000.0
    FakeDateTime._mock_now = datetime.datetime.fromtimestamp(now_ts, tz=KYIV_TZ)

    captured_messages = []

    for quiet_key, quiet_val in [
        ("quiet_status", "quiet"),
        ("quiet_mode", "forced_on"),
    ]:
        state.clear()
        state.update(
            {
                "status": "up",
                "alert_status": "clear",
                "alert_type": "clear",
                "alert_types": [],
                quiet_key: quiet_val,
            }
        )
        captured_messages.clear()

        with (
            patch(
                "app.light_service.get_air_raid_alert",
                return_value={
                    "city": True,
                    "type": "red",
                    "types": ["red"],
                    "location": "Київ",
                },
            ),
            patch("app.light_service.datetime.datetime", FakeDateTime),
            patch("app.light_service.StorageUtils.load_json_async", return_value=[]),
            patch("app.light_service.StorageUtils.save_json_async", return_value=True),
            patch("app.light_service.save_state", return_value=True),
            patch("app.light_service.load_state", return_value=None),
            patch(
                "app.light_service.send_telegram",
                side_effect=lambda msg: captured_messages.append(msg),
            ),
            patch(
                "app.light_service.get_config",
                return_value={
                    "advanced": {"notifications": {"telegram_air_raid_alerts": True}}
                },
            ),
        ):
            asyncio.run(_alerts_loop_iteration())

        assert len(captured_messages) == 0, (
            f"Expected 0 messages when {quiet_key}={quiet_val}, got {len(captured_messages)}"
        )
        assert state.get("alert_type") == "red"


def test_alerts_loop_iteration_notified_when_active():
    import asyncio
    from app.light_service import _alerts_loop_iteration, state

    class FakeDateTime(datetime.datetime):
        _mock_now = None

        @classmethod
        def now(cls, tz=None):
            return cls._mock_now or super().now(tz=tz)

    now_ts = 1775000000.0
    FakeDateTime._mock_now = datetime.datetime.fromtimestamp(now_ts, tz=KYIV_TZ)

    state.clear()
    state.update(
        {
            "status": "up",
            "alert_status": "clear",
            "alert_type": "clear",
            "alert_types": [],
            "quiet_status": "active",
            "quiet_mode": "auto",
        }
    )
    captured_messages = []

    with (
        patch(
            "app.light_service.get_air_raid_alert",
            return_value={
                "city": True,
                "type": "red",
                "types": ["red"],
                "location": "Київ",
            },
        ),
        patch("app.light_service.datetime.datetime", FakeDateTime),
        patch("app.light_service.StorageUtils.load_json_async", return_value=[]),
        patch("app.light_service.StorageUtils.save_json_async", return_value=True),
        patch("app.light_service.save_state", return_value=True),
        patch("app.light_service.load_state", return_value=None),
        patch(
            "app.light_service.send_telegram",
            side_effect=lambda msg: captured_messages.append(msg),
        ),
        patch(
            "app.light_service.get_config",
            return_value={
                "advanced": {"notifications": {"telegram_air_raid_alerts": True}}
            },
        ),
    ):
        asyncio.run(_alerts_loop_iteration())

    assert len(captured_messages) == 1
    assert "ЧЕРВОНИЙ РІВЕНЬ НЕБЕЗПЕКИ" in captured_messages[0]


def test_parse_typed_alerts_v3_compact_format():
    # Yellow alert with al=1 and luid=31
    yellow_res = parse_typed_alerts([{"luid": 31, "al": 1}])
    assert yellow_res["type"] == "yellow"
    assert yellow_res["status"] == "warning"
    assert yellow_res["city"] is True

    # Red alert with luid=31 and no al (standard official sirens)
    red_res = parse_typed_alerts([{"luid": 31, "t": "o"}])
    assert red_res["type"] == "red"
    assert red_res["status"] == "active"
    assert red_res["city"] is True

    # Red alert with al=2
    red_res2 = parse_typed_alerts([{"luid": 31, "al": 2}])
    assert red_res2["type"] == "red"
    assert red_res2["city"] is True


def test_get_air_raid_alert_preserves_yellow_when_jaam_enabled():
    mock_typed = Mock(status_code=200)
    mock_typed.json.return_value = {"alerts": [{"luid": 31, "al": 1}]}

    mock_jaam = Mock(status_code=200)
    mock_jaam.json.return_value = {"states": {"м. Київ": {"enabled": True}}}

    def mock_get(url, *args, **kwargs):
        if "alerts.in.ua" in url:
            return mock_typed
        if "jaam.net.ua" in url:
            return mock_jaam
        raise requests.exceptions.ConnectionError("Unknown URL")

    with patch("app.light_service.requests.get", side_effect=mock_get):
        result = get_air_raid_alert()

    assert result["type"] == "yellow"
    assert result["status"] == "warning"
    assert result["source"] == "alerts.in.ua"


# --- Dnipro location preset -------------------------------------------------


def test_parse_typed_alerts_dnipro_city_by_name():
    records = [{"n": "🔴 м. Дніпро", "m": "Повітряна тривога"}]

    result = parse_typed_alerts(records, location_key="dnipro")

    assert result["city"] is True
    assert result["type"] == "red"
    assert result["location"] == "м. Дніпро"
    assert result["area"] == "м. Дніпро"
    assert result["area_en"] == "Dnipro"


def test_parse_typed_alerts_dnipro_raion_counts_as_city():
    # Compact v3 record for Дніпровський район (luid 44) in oblast loi 5.
    records = [{"al": 1, "t": "r", "src": 4, "luid": 44, "loi": 5}]

    result = parse_typed_alerts(records, location_key="dnipro")

    assert result["city"] is True
    assert result["type"] == "yellow"
    assert result["location"] == "м. Дніпро"


def test_parse_typed_alerts_dnipro_hromada_only_inside_dnipro_raion():
    in_raion = [
        {"at": 1, "n": "Дніпровська", "t": "h", "lruid": 44, "luid": 1, "loi": 5}
    ]
    other_raion = [
        {"at": 1, "n": "Дніпровська", "t": "h", "lruid": 47, "luid": 1, "loi": 5}
    ]

    assert parse_typed_alerts(in_raion, location_key="dnipro")["city"] is True
    result = parse_typed_alerts(other_raion, location_key="dnipro")
    assert result["city"] is False
    assert result["region"] is True


def test_parse_typed_alerts_dnipro_other_raion_is_region_only():
    # Нікопольський район (luid 47) alert: oblast background, not the city.
    records = [
        {"al": 1, "n": "Нікопольський", "t": "r", "src": 4, "luid": 47, "loi": 5}
    ]

    result = parse_typed_alerts(records, location_key="dnipro")

    assert result["city"] is False
    assert result["region"] is True
    assert result["type"] == "clear"
    assert result["location"] == "Тривоги немає"


def test_parse_typed_alerts_dnipro_ignores_kyiv_and_vice_versa():
    kyiv = [{"luid": 31, "m": "Повітряна тривога"}]
    dnipro = [{"luid": 44, "loi": 5, "m": "Повітряна тривога"}]

    assert parse_typed_alerts(kyiv, location_key="dnipro")["city"] is False
    assert parse_typed_alerts(dnipro, location_key="kyiv")["city"] is False
    assert parse_typed_alerts(kyiv, location_key="kyiv")["city"] is True


def test_parse_alert_states_dnipro_oblast_is_region_only():
    states = {
        "Київ": {"enabled": True},
        "Дніпропетровська область": {"enabled": True, "district": True},
    }

    result = parse_alert_states(states, "enabled", location_key="dnipro")

    # Legacy feeds have no Dnipro city entry: never report a definitive clear.
    assert result["city"] is False
    assert result["region"] is True
    assert result["type"] == "unknown"
    assert result["status"] == "unknown"
    assert result["area"] == "м. Дніпро"
    assert result["location_key"] == "dnipro"


def test_parse_alert_states_kyiv_legacy_clear_is_still_definitive():
    states = {"Київ": {"enabled": False}, "Київська область": {"enabled": False}}

    result = parse_alert_states(states, "enabled", location_key="kyiv")

    assert result["type"] == "clear"
    assert result["status"] == "clear"


def test_get_air_raid_alert_dnipro_typed_outage_returns_unknown_not_clear():
    jaam_response = Mock(status_code=200)
    jaam_response.json.return_value = {
        "states": {"Дніпропетровська область": {"enabled": False}}
    }

    def mock_get(url, *args, **kwargs):
        if "alerts.in.ua" in url:
            raise requests.exceptions.ConnectionError("down")
        if "jaam.net.ua" in url:
            return jaam_response
        raise requests.exceptions.ConnectionError("down")

    cfg = {"sources": {"air_raid": {"location": "dnipro"}}}
    with (
        patch("app.light_service.get_config", return_value=cfg),
        patch("app.light_service.requests.get", side_effect=mock_get),
    ):
        result = get_air_raid_alert()

    assert result["type"] == "unknown"


def test_get_air_raid_alert_uses_configured_dnipro_location():
    response = Mock(status_code=200)
    response.json.return_value = {
        "alerts": [{"n": "🔴 м. Дніпро", "m": "Повітряна тривога"}]
    }
    cfg = {"sources": {"air_raid": {"location": "dnipro"}}}

    with (
        patch("app.light_service.get_config", return_value=cfg),
        patch("app.light_service.requests.get", return_value=response),
    ):
        result = get_air_raid_alert()

    assert result["type"] == "red"
    assert result["location"] == "м. Дніпро"


def test_get_air_raid_alert_unknown_location_falls_back_to_kyiv():
    response = Mock(status_code=200)
    response.json.return_value = {
        "alerts": [{"n": "🔴 Київ", "m": "Повітряна тривога"}]
    }
    cfg = {"sources": {"air_raid": {"location": "unknown_city"}}}

    with (
        patch("app.light_service.get_config", return_value=cfg),
        patch("app.light_service.requests.get", return_value=response),
    ):
        result = get_air_raid_alert()

    assert result["location"] == "м. Київ"
    assert result["area"] == "м. Київ"


def test_admin_config_keeps_air_raid_location():
    from app.models import AdminConfigRequest

    req = AdminConfigRequest(sources={"air_raid": {"location": "dnipro"}})

    dumped = req.get_app_config().model_dump()
    assert dumped["sources"]["air_raid"]["location"] == "dnipro"
    assert AdminConfigRequest().get_app_config().model_dump()["sources"][
        "air_raid"
    ] == {"location": "kyiv"}


def test_alerts_loop_location_change_does_not_inherit_previous_city_alert():
    """Switching Kyiv -> Dnipro while both are red must not reuse Kyiv's state."""
    import asyncio
    import time as _time
    from app.light_service import _alerts_loop_iteration, state

    kyiv_start = _time.time() - 3600
    state.clear()
    state.update(
        {
            "status": "up",
            "alert_status": "active",
            "alert_type": "red",
            "alert_types": ["red"],
            "alert_start_times": {"red": kyiv_start},
            "alert_start_time": kyiv_start,
            # No alert_location: legacy state is treated as Kyiv.
        }
    )
    air_raid_log = [{"timestamp": kyiv_start, "event": "active", "alert_type": "red"}]
    captured_messages = []

    async def mock_load_json(path, default=None):
        if "state" in path:
            return dict(state)
        if "air_raid_log" in path:
            return list(air_raid_log)
        return default

    async def mock_save_json(path, data):
        if "air_raid_log" in path:
            air_raid_log[:] = data
        return True

    dnipro_red = {
        "city": True,
        "region": True,
        "status": "active",
        "type": "red",
        "types": ["red"],
        "location": "м. Дніпро",
        "area": "м. Дніпро",
        "location_key": "dnipro",
    }

    with (
        patch("app.light_service.get_air_raid_alert", return_value=dnipro_red),
        patch(
            "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
        ),
        patch(
            "app.light_service.StorageUtils.save_json_async", side_effect=mock_save_json
        ),
        patch("app.light_service.save_state", return_value=True),
        patch("app.light_service.load_state", return_value=None),
        patch("app.light_service._executor.submit", side_effect=lambda f, *a: f(*a)),
        patch("app.light_service.trigger_daily_report_update"),
        patch("app.light_service.trigger_weekly_report_update"),
        patch(
            "app.light_service.send_telegram",
            side_effect=lambda msg: captured_messages.append(msg),
        ),
        patch(
            "app.light_service.get_config",
            return_value={
                "advanced": {"notifications": {"telegram_air_raid_alerts": True}}
            },
        ),
    ):
        asyncio.run(_alerts_loop_iteration())

    # Dnipro red is a new alert with its own start time and notification.
    assert state["alert_location"] == "dnipro"
    assert state["alert_start_times"]["red"] > kyiv_start
    assert len(captured_messages) == 1
    assert "Дніпро" in captured_messages[0]
    # Kyiv's open red was closed in history before Dnipro's red started.
    events = [(e.get("event"), e.get("reason")) for e in air_raid_log]
    assert events == [
        ("active", None),
        ("clear", "location_change"),
        ("active", None),
    ]


def test_alerts_loop_same_location_keeps_existing_alert():
    import asyncio
    import time as _time
    from app.light_service import _alerts_loop_iteration, state

    start = _time.time() - 600
    state.clear()
    state.update(
        {
            "alert_status": "active",
            "alert_type": "red",
            "alert_types": ["red"],
            "alert_start_times": {"red": start},
            "alert_location": "dnipro",
        }
    )
    air_raid_log = [{"timestamp": start, "event": "active", "alert_type": "red"}]

    async def mock_load_json(path, default=None):
        if "state" in path:
            return dict(state)
        if "air_raid_log" in path:
            return list(air_raid_log)
        return default

    send = Mock()
    with (
        patch(
            "app.light_service.get_air_raid_alert",
            return_value={
                "city": True,
                "type": "red",
                "types": ["red"],
                "location": "м. Дніпро",
                "location_key": "dnipro",
            },
        ),
        patch(
            "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
        ),
        patch("app.light_service.StorageUtils.save_json_async", return_value=True),
        patch("app.light_service.save_state", return_value=True),
        patch("app.light_service.load_state", return_value=None),
        patch("app.light_service.send_telegram", send),
    ):
        asyncio.run(_alerts_loop_iteration())

    send.assert_not_called()
    assert state["alert_start_times"]["red"] == start


def _run_location_switch(state_before, air_raid_log, current_alert):
    """Run one alerts-loop iteration with in-memory state/history."""
    import asyncio
    from app.light_service import _alerts_loop_iteration, state

    state.clear()
    state.update(state_before)
    daily = Mock()
    send = Mock()

    async def mock_load_json(path, default=None):
        if "state" in path:
            return dict(state)
        if "air_raid_log" in path:
            return list(air_raid_log)
        return default

    async def mock_save_json(path, data):
        if "air_raid_log" in path:
            air_raid_log[:] = data
        return True

    with (
        patch("app.light_service.get_air_raid_alert", return_value=current_alert),
        patch(
            "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
        ),
        patch(
            "app.light_service.StorageUtils.save_json_async", side_effect=mock_save_json
        ),
        patch("app.light_service.save_state", return_value=True),
        patch("app.light_service.load_state", return_value=None),
        patch("app.light_service.send_telegram", send),
        patch("app.light_service.trigger_daily_report_update", daily),
        patch("app.light_service.trigger_weekly_report_update"),
    ):
        asyncio.run(_alerts_loop_iteration())
    return state, daily, send


DNIPRO_CLEAR = {
    "city": False,
    "region": False,
    "status": "clear",
    "type": "clear",
    "types": [],
    "location": "Тривоги немає",
    "location_key": "dnipro",
}


def test_location_change_closes_open_history_even_if_state_is_clear():
    # History says Kyiv red is open, but state was saved as clear.
    log = [{"timestamp": 1000.0, "event": "active", "alert_type": "red"}]
    state, daily, send = _run_location_switch(
        {"alert_status": "clear", "alert_type": "clear", "alert_types": []},
        log,
        DNIPRO_CLEAR,
    )

    assert [(e["event"], e.get("reason")) for e in log] == [
        ("active", None),
        ("clear", "location_change"),
    ]
    assert state["alert_location"] == "dnipro"
    # Closing the interval refreshes reports but stays silent in Telegram.
    daily.assert_called_once()
    send.assert_not_called()


def test_location_change_closes_legacy_untyped_history_entry():
    log = [{"timestamp": 1000.0, "event": "active"}]  # legacy = red
    _run_location_switch(
        {"alert_status": "active", "alert_type": "red", "alert_types": ["red"]},
        log,
        DNIPRO_CLEAR,
    )

    assert log[-1]["event"] == "clear"
    assert log[-1]["alert_type"] == "red"
    assert log[-1]["reason"] == "location_change"
    from app.light_service import _open_alert_types_in_history

    assert _open_alert_types_in_history(log) == set()


def test_location_change_does_not_duplicate_closed_history():
    log = [
        {"timestamp": 1000.0, "event": "active", "alert_type": "red"},
        {"timestamp": 2000.0, "event": "clear", "alert_type": "red"},
    ]
    _, daily, _ = _run_location_switch(
        {"alert_status": "clear", "alert_type": "clear", "alert_types": []},
        log,
        DNIPRO_CLEAR,
    )

    assert len(log) == 2
    daily.assert_not_called()


# --- Retry safety on failed state save -------------------------------------


def test_location_change_state_save_failure_retry_does_not_close_or_duplicate_new_city_alert():
    """If save_state fails after writing Kyiv clear + Dnipro active, retry must not re-close Dnipro."""
    import asyncio
    import time as _time
    from app.light_service import _alerts_loop_iteration, state

    kyiv_start = _time.time() - 3600
    persisted_state = {
        "status": "up",
        "alert_status": "active",
        "alert_type": "red",
        "alert_types": ["red"],
        "alert_start_times": {"red": kyiv_start},
        "alert_start_time": kyiv_start,
        # No alert_location: legacy Kyiv state.
    }
    state.clear()
    state.update(persisted_state)
    air_raid_log = [{"timestamp": kyiv_start, "event": "active", "alert_type": "red"}]
    captured_messages = []
    save_attempts = {"count": 0}

    async def mock_load_json(path, default=None):
        if "state" in path:
            return dict(persisted_state)
        if "air_raid_log" in path:
            return list(air_raid_log)
        return default

    async def mock_save_json(path, data):
        if "air_raid_log" in path:
            air_raid_log[:] = data
        return True

    async def mock_save_state():
        save_attempts["count"] += 1
        if save_attempts["count"] == 1:
            return False
        persisted_state.clear()
        persisted_state.update(state)
        return True

    dnipro_red = {
        "city": True,
        "region": True,
        "status": "active",
        "type": "red",
        "types": ["red"],
        "location": "м. Дніпро",
        "area": "м. Дніпро",
        "location_key": "dnipro",
    }

    with (
        patch("app.light_service.get_air_raid_alert", return_value=dnipro_red),
        patch(
            "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
        ),
        patch(
            "app.light_service.StorageUtils.save_json_async", side_effect=mock_save_json
        ),
        patch("app.light_service.save_state", side_effect=mock_save_state),
        patch("app.light_service.load_state", return_value=None),
        patch("app.light_service._executor.submit", side_effect=lambda f, *a: f(*a)),
        patch("app.light_service.trigger_daily_report_update"),
        patch("app.light_service.trigger_weekly_report_update"),
        patch(
            "app.light_service.send_telegram",
            side_effect=lambda msg: captured_messages.append(msg),
        ),
        patch(
            "app.light_service.get_config",
            return_value={
                "advanced": {"notifications": {"telegram_air_raid_alerts": True}}
            },
        ),
    ):
        # Iteration 1: closes Kyiv, appends Dnipro active, then state save fails.
        asyncio.run(_alerts_loop_iteration())
        first_dnipro_ts = air_raid_log[-1]["timestamp"]
        # Iteration 2: reloads old persisted Kyiv state; must NOT close/reopen Dnipro,
        # and emits the unsent Dnipro start notification exactly once.
        asyncio.run(_alerts_loop_iteration())
        # Iteration 3: state is now persisted as Dnipro red; must be a complete no-op.
        asyncio.run(_alerts_loop_iteration())

    events = [
        (e.get("event"), e.get("reason"), e.get("location")) for e in air_raid_log
    ]
    assert events == [
        ("active", None, None),
        ("clear", "location_change", "kyiv"),
        ("active", None, "dnipro"),
    ]
    assert save_attempts["count"] == 2
    assert persisted_state["alert_location"] == "dnipro"
    assert persisted_state["alert_type"] == "red"
    assert persisted_state["alert_start_times"]["red"] == first_dnipro_ts
    assert len(captured_messages) == 1
    assert "Дніпро" in captured_messages[0]


def test_location_change_to_clear_state_save_failure_retry_is_idempotent():
    import asyncio
    from app.light_service import _alerts_loop_iteration, state

    persisted_state = {
        "alert_status": "active",
        "alert_type": "red",
        "alert_types": ["red"],
    }
    state.clear()
    state.update(persisted_state)
    air_raid_log = [{"timestamp": 1000.0, "event": "active", "alert_type": "red"}]
    save_attempts = {"count": 0}

    async def mock_load_json(path, default=None):
        if "state" in path:
            return dict(persisted_state)
        if "air_raid_log" in path:
            return list(air_raid_log)
        return default

    async def mock_save_json(path, data):
        if "air_raid_log" in path:
            air_raid_log[:] = data
        return True

    async def mock_save_state():
        save_attempts["count"] += 1
        if save_attempts["count"] == 1:
            return False
        persisted_state.clear()
        persisted_state.update(state)
        return True

    with (
        patch("app.light_service.get_air_raid_alert", return_value=DNIPRO_CLEAR),
        patch(
            "app.light_service.StorageUtils.load_json_async", side_effect=mock_load_json
        ),
        patch(
            "app.light_service.StorageUtils.save_json_async", side_effect=mock_save_json
        ),
        patch("app.light_service.save_state", side_effect=mock_save_state),
        patch("app.light_service.load_state", return_value=None),
        patch("app.light_service.send_telegram", Mock()),
        patch("app.light_service.trigger_daily_report_update"),
        patch("app.light_service.trigger_weekly_report_update"),
    ):
        asyncio.run(_alerts_loop_iteration())
        asyncio.run(_alerts_loop_iteration())

    assert [(e["event"], e.get("reason")) for e in air_raid_log] == [
        ("active", None),
        ("clear", "location_change"),
    ]
    assert persisted_state["alert_location"] == "dnipro"
    assert persisted_state["alert_type"] == "clear"


# --- Disabled mode ('off') --------------------------------------------------


def test_get_air_raid_alert_disabled_makes_no_http_requests():
    for cfg in (
        {"sources": {"air_raid": {"location": "off"}}},
        {"sources": {"air_raid": {"location": "disabled"}}},
        {"sources": {"air_raid": {"location": "none"}}},
        {"sources": {"air_raid": {"location": "dnipro", "enabled": False}}},
    ):
        mock_get = Mock()
        with (
            patch("app.light_service.get_config", return_value=cfg),
            patch("app.light_service.requests.get", mock_get),
        ):
            result = get_air_raid_alert()

        mock_get.assert_not_called()
        assert result["type"] == "disabled"
        assert result["status"] == "disabled"
        assert result["location_key"] == "off"
        assert result["enabled"] is False


def test_alerts_loop_switch_to_disabled_closes_history_silently_and_idempotently():
    log = [{"timestamp": 1000.0, "event": "active", "alert_type": "red"}]
    disabled_alert = {
        "city": False,
        "region": False,
        "status": "disabled",
        "type": "disabled",
        "types": [],
        "location": "Вимкнено",
        "area": "",
        "area_en": "",
        "location_key": "off",
        "enabled": False,
    }
    state_after, daily, send = _run_location_switch(
        {"alert_status": "active", "alert_type": "red", "alert_types": ["red"]},
        log,
        disabled_alert,
    )

    assert [(e["event"], e.get("reason")) for e in log] == [
        ("active", None),
        ("clear", "location_change"),
    ]
    assert state_after["alert_location"] == "off"
    assert state_after["alert_status"] == "disabled"
    assert state_after["alert_type"] == "disabled"
    assert state_after["alert_types"] == []
    daily.assert_called_once()
    send.assert_not_called()

    # Subsequent poll while already disabled is a no-op.
    _, daily2, send2 = _run_location_switch(dict(state_after), log, disabled_alert)
    assert len(log) == 2
    daily2.assert_not_called()
    send2.assert_not_called()


# --- Multi-city Ukraine coverage -------------------------------------------


def test_parse_typed_alerts_kharkiv_and_jaam_vs_ubilling_fallback():
    city_rec = [{"t": "c", "luid": 6293, "lruid": 124, "loi": 2, "n": "м. Харків"}]
    other_raion = [{"t": "r", "luid": 122, "loi": 2, "n": "Чугуївський"}]
    oblast_wide = [{"t": "o", "luid": 22}]

    assert parse_typed_alerts(city_rec, location_key="kharkiv")["city"] is True
    assert parse_typed_alerts(oblast_wide, location_key="kharkiv")["city"] is True
    res_other = parse_typed_alerts(other_raion, location_key="kharkiv")
    assert res_other["city"] is False
    assert res_other["region"] is True

    # JAAM has dedicated Kharkiv city key.
    jaam_states = {
        "м. Харків та Харківська територіальна громада": {"enabled": True},
        "Харківська область": {"enabled": True},
    }
    jaam_res = parse_alert_states(jaam_states, "enabled", location_key="kharkiv")
    assert jaam_res["city"] is True
    assert jaam_res["type"] == "red"

    # Ubilling only has oblast key -> unknown, not false clear.
    ubilling_states = {"Харківська область": {"alertnow": False}}
    ub_res = parse_alert_states(ubilling_states, "alertnow", location_key="kharkiv")
    assert ub_res["type"] == "unknown"


def test_parse_typed_alerts_zaporizhzhia_and_jaam_vs_ubilling():
    city_rec = [{"t": "c", "luid": 5564, "lruid": 149, "loi": 16}]
    assert parse_typed_alerts(city_rec, location_key="zaporizhzhia")["city"] is True

    jaam_states = {
        "м. Запоріжжя та Запорізька територіальна громада": {"enabled": False},
        "Запорізька область": {"enabled": True},
    }
    jaam_res = parse_alert_states(jaam_states, "enabled", location_key="zaporizhzhia")
    assert jaam_res["city"] is False
    assert jaam_res["region"] is True
    assert jaam_res["type"] == "clear"

    ub_res = parse_alert_states(
        {"Запорізька область": {"alertnow": False}},
        "alertnow",
        location_key="zaporizhzhia",
    )
    assert ub_res["type"] == "unknown"


def test_parse_typed_alerts_regional_centers_and_kyiv_oblast():
    # Lviv: raion 90 is city, raion 89 (Stryi) is region-only, oblast t='o' is city.
    assert (
        parse_typed_alerts([{"t": "r", "luid": 90, "loi": 19}], location_key="lviv")[
            "city"
        ]
        is True
    )
    lviv_other = parse_typed_alerts(
        [{"t": "r", "luid": 89, "loi": 19}], location_key="lviv"
    )
    assert lviv_other["city"] is False
    assert lviv_other["region"] is True
    assert (
        parse_typed_alerts([{"t": "o", "luid": 27}], location_key="lviv")["city"]
        is True
    )

    # Odesa, Poltava, Vinnytsia, Kryvyi Rih
    assert (
        parse_typed_alerts([{"t": "r", "luid": 104, "loi": 17}], location_key="odesa")[
            "city"
        ]
        is True
    )
    assert (
        parse_typed_alerts(
            [{"t": "r", "luid": 109, "loi": 18}], location_key="poltava"
        )["city"]
        is True
    )
    assert (
        parse_typed_alerts(
            [{"t": "r", "luid": 36, "loi": 3}], location_key="vinnytsia"
        )["city"]
        is True
    )
    assert (
        parse_typed_alerts(
            [{"t": "r", "luid": 46, "loi": 5}], location_key="kryvyi_rih"
        )["city"]
        is True
    )

    # Kyiv Oblast matches luid 14 / loi 8 / JAAM oblast key.
    assert (
        parse_typed_alerts([{"t": "o", "luid": 14}], location_key="kyiv_region")["city"]
        is True
    )
    assert (
        parse_typed_alerts(
            [{"t": "r", "luid": 75, "loi": 8}], location_key="kyiv_region"
        )["city"]
        is True
    )
    assert (
        parse_alert_states(
            {"Київська область": {"enabled": True}},
            "enabled",
            location_key="kyiv_region",
        )["city"]
        is True
    )

    # Kyiv city MUST still isolate Kyiv Oblast as region-only.
    kyiv_res = parse_typed_alerts([{"t": "o", "luid": 14}], location_key="kyiv")
    assert kyiv_res["city"] is False
    assert kyiv_res["region"] is True


def test_admin_data_exposes_city_presets_and_config_preserves_sources():
    from app.locations import get_public_city_presets
    from app.models import AdminConfigRequest

    presets = get_public_city_presets()
    keys = {p["key"] for p in presets}
    assert {
        "kyiv",
        "kyiv_region",
        "dnipro",
        "kryvyi_rih",
        "kharkiv",
        "odesa",
        "lviv",
        "zaporizhzhia",
        "poltava",
        "off",
    }.issubset(keys)

    req = AdminConfigRequest(
        sources={
            "air_raid": {"location": "dnipro", "enabled": True},
            "yasno": {
                "enabled": True,
                "name": "Yasno",
                "region_id": "3",
                "dso_id": "301",
            },
            "github": {"enabled": True, "name": "ДТЕК"},
        }
    )
    dumped = req.get_app_config().model_dump()
    assert dumped["sources"]["air_raid"] == {"location": "dnipro", "enabled": True}
    assert dumped["sources"]["yasno"]["region_id"] == "3"
    assert dumped["sources"]["yasno"]["dso_id"] == "301"
    assert dumped["sources"]["github"]["enabled"] is True


def test_admin_data_endpoint_includes_presets_payload(tmp_path):
    from fastapi.testclient import TestClient
    from app import main

    client = TestClient(main.app)
    token = "test-admin-token-123456"
    with (
        patch.object(main, "DATA_DIR", str(tmp_path)),
        patch.object(main, "EVENT_LOG_FILE", str(tmp_path / "event_log.json")),
        patch.object(main, "check_admin_token", return_value=True),
        patch.object(main, "load_state", return_value=None),
        patch.dict(main.state, {"admin_token": token}, clear=False),
    ):
        resp = client.get("/api/admin/data")

    assert resp.status_code == 200
    data = resp.json()
    assert "presets" in data
    city_keys = {c["key"] for c in data["presets"]["cities"]}
    assert "kyiv" in city_keys
    assert "dnipro" in city_keys
    assert "lviv" in city_keys
    assert "off" in city_keys
    assert any(op["id"] == "3:301" for op in data["presets"]["yasno_operators"])
    assert "dnipro" in data["presets"]["github_regions"]
