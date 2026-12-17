import datetime
import json
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pytest

from app.light_service import format_event_message
from app.reports.daily import build_report_caption
from app.voltage_service import (
    format_voltage_status_line,
    format_voltage_value,
    get_daily_voltage_status,
    get_daily_voltage_summary,
    get_recent_average_voltage,
    get_voltage_status,
    load_voltage_history,
    normalize_grid_voltage,
    record_voltage_sample,
)

with patch("scripts.bootstrap.perform_cold_start_if_needed"):
    import app.main

KYIV_TZ = ZoneInfo("Europe/Kyiv")
client = TestClient(app.main.app)


def test_normalize_and_format_voltage_values():
    assert normalize_grid_voltage(None) is None
    assert normalize_grid_voltage(True) is None
    assert normalize_grid_voltage("invalid") is None
    assert normalize_grid_voltage(float("nan")) is None
    assert normalize_grid_voltage(float("inf")) is None
    assert normalize_grid_voltage(0.0) is None
    assert normalize_grid_voltage(-0.1) is None
    assert normalize_grid_voltage(49.9) is None
    assert normalize_grid_voltage(350.1) is None

    assert normalize_grid_voltage(221.44) == 221.4
    assert normalize_grid_voltage("220.0") == 220.0
    assert format_voltage_value(220.0) == "220"
    assert format_voltage_value(215.3) == "215"
    assert format_voltage_value(215.5) == "216"
    assert format_voltage_value(216.1) == "216"
    assert format_voltage_value(221.4) == "221"


def test_voltage_history_record_prune_and_aggregates(tmp_path):
    base_dt = datetime.datetime(2026, 12, 16, 12, 0, 0, tzinfo=KYIV_TZ)
    base_ts = base_dt.timestamp()

    # Old sample (>14 days old) should be pruned when newer samples arrive
    record_voltage_sample(215.0, base_ts - (15 * 86400), data_dir=str(tmp_path))
    # Outage/invalid values must be ignored
    assert record_voltage_sample(0.0, base_ts, data_dir=str(tmp_path)) is None
    assert record_voltage_sample("nan", base_ts, data_dir=str(tmp_path)) is None

    # 10 samples across [11:51..12:00]
    voltages = [218.0, 219.0, 220.0, 221.0, 222.0, 220.0, 221.0, 222.0, 223.0, 224.0]
    for idx, val in enumerate(voltages):
        ts = base_ts - (9 - idx) * 60
        assert record_voltage_sample(val, ts, data_dir=str(tmp_path)) == val

    # Earlier sample today outside the 10-min lookback window
    early_ts = (base_dt - datetime.timedelta(hours=3)).timestamp()
    record_voltage_sample(210.0, early_ts, data_dir=str(tmp_path))

    history = load_voltage_history(str(tmp_path))
    assert len(history) == 11  # pruned old 15d sample

    avg_10m, cnt_10m = get_recent_average_voltage(
        base_ts, window_seconds=600, data_dir=str(tmp_path)
    )
    assert cnt_10m == 10
    assert avg_10m == 221.0

    daily_summary = get_daily_voltage_summary(
        base_dt.date(), base_dt, data_dir=str(tmp_path)
    )
    assert daily_summary is not None
    assert daily_summary["min_v"] == 210.0
    assert daily_summary["max_v"] == 224.0
    assert daily_summary["count"] == 11
    assert daily_summary["avg_v"] == 220.0


def test_format_event_message_includes_avg_voltage_on_light_up():
    event_up_ts = datetime.datetime(2026, 10, 9, 9, 23, tzinfo=KYIV_TZ).timestamp()
    prev_down_ts = event_up_ts - (3 * 3600 + 12 * 60)

    with (
        patch(
            "app.light_service.get_deviation_info",
            return_value="Увімкнули раніше на 6 хв",
        ),
        patch(
            "app.light_service.get_next_scheduled_event",
            return_value={
                "time_left_sec": 5 * 3600 + 36 * 60,
                "interval": "15:00-18:30",
            },
        ),
        patch("app.light_service.get_config", return_value={"ui": {"text": {}}}),
    ):
        msg = format_event_message(True, event_up_ts, prev_down_ts, avg_voltage=221.4)

    expected = (
        "🟢 <b>09:23 Світло з'явилося</b>\n"
        "⌛ На 6 хв раніше графіка\n"
        "❌ не було 3 г 12 хв\n"
        "✅ Напруга в нормі: 221 В\n"
        "🗓 Вимкнення через ~ 5 г 36 хв,\n"
        "⏱ (15:00-18:30)"
    )
    assert msg == expected

    # Off-grid/zero voltage must not be included
    with (
        patch("app.light_service.get_deviation_info", return_value=""),
        patch("app.light_service.get_next_scheduled_event", return_value=None),
        patch("app.light_service.get_config", return_value={"ui": {"text": {}}}),
    ):
        msg_zero = format_event_message(
            True, event_up_ts, prev_down_ts, avg_voltage=0.0
        )
        msg_down = format_event_message(
            False, event_up_ts, prev_down_ts, avg_voltage=221.4
        )
    assert "Напруга" not in msg_zero
    assert "Напруга" not in msg_down


def test_daily_report_captions_include_10m_and_daily_voltage_summary(tmp_path):
    target_date = datetime.date(2026, 12, 16)
    now_live = datetime.datetime(2026, 12, 16, 14, 20, 0, tzinfo=KYIV_TZ)

    # Samples at 09:00 and 14:11..14:20
    record_voltage_sample(
        212.0,
        datetime.datetime(2026, 12, 16, 9, 0, 0, tzinfo=KYIV_TZ).timestamp(),
        data_dir=str(tmp_path),
    )
    for minute in range(11, 21):
        record_voltage_sample(
            224.0 if minute % 2 == 0 else 222.0,
            datetime.datetime(2026, 12, 16, 14, minute, 0, tzinfo=KYIV_TZ).timestamp(),
            data_dir=str(tmp_path),
        )

    with patch("app.reports.daily.DATA_DIR", str(tmp_path)):
        caption_live, *_ = build_report_caption(
            target_date, 5 * 3600, 1 * 3600, [True] * 48, now_live, is_final=False
        )
        # During an outage later at 16:00 (no samples in last 10 min), fallback line appears
        now_outage = datetime.datetime(2026, 12, 16, 16, 0, 0, tzinfo=KYIV_TZ)
        caption_outage, *_ = build_report_caption(
            target_date, 5 * 3600, 2 * 3600, [True] * 48, now_outage, is_final=False
        )
        # Final report summarizes full-day voltage (min/avg/max)
        caption_final, *_ = build_report_caption(
            target_date, 20 * 3600, 4 * 3600, [True] * 48, now_outage, is_final=True
        )

    assert "✅ Напруга в нормі (10 хв): ~223 В" in caption_live
    assert "⚡ Напруга (10 хв): відсутня (сер. за добу ~222 В)" in caption_outage
    assert (
        "✅ <b>Напруга в нормі:</b> сер. 222 В (мін. 212 В — макс. 224 В)"
        in caption_final
    )


def test_push_api_passes_avg_voltage_on_recovery_and_records_history(tmp_path):
    mock_state = {
        "secret_key": "valid_key",
        "status": "down",
        "went_down_at": 1797400000.0,
        "quiet_status": "active",
        "quiet_mode": "auto",
    }
    sent_messages = []

    with (
        patch("app.main.DATA_DIR", str(tmp_path)),
        patch("app.main.state", mock_state),
        patch("app.main.load_state", new=AsyncMock()),
        patch("app.main.save_state", new=AsyncMock()),
        patch("app.main.log_event", new=AsyncMock()),
        patch("app.main.broadcast_state_update", new=AsyncMock()),
        patch(
            "app.main._safe_send_telegram",
            side_effect=lambda msg: sent_messages.append(msg),
        ),
        patch("app.main._safe_send_push_notification", new=AsyncMock()),
        patch("app.light_service.get_deviation_info", return_value=""),
        patch("app.light_service.get_next_scheduled_event", return_value=None),
        patch("app.light_service.get_config", return_value={"ui": {"text": {}}}),
    ):
        resp = client.get("/api/push/valid_key?voltage=221.5&avg_voltage=220.4")

    assert resp.status_code == 200
    assert mock_state["status"] == "up"
    assert mock_state["last_voltage_v"] == 221.5
    assert len(sent_messages) == 1
    assert "✅ Напруга в нормі: 220 В" in sent_messages[0]

    saved_file = tmp_path / "voltage_history.json"
    assert saved_file.is_file()
    saved = json.loads(saved_file.read_text(encoding="utf-8"))
    assert len(saved) == 1
    assert saved[0]["voltage"] == 221.5

    # Invalid query parameter must not crash push endpoint or store bogus reading
    with (
        patch("app.main.DATA_DIR", str(tmp_path)),
        patch("app.main.state", mock_state),
        patch("app.main.load_state", new=AsyncMock()),
        patch("app.main.save_state", new=AsyncMock()),
    ):
        bad_resp = client.get("/api/push/valid_key?voltage=badvalue")
    assert bad_resp.status_code == 200
    assert len(json.loads(saved_file.read_text(encoding="utf-8"))) == 1


def test_corrupted_history_is_preserved_and_storage_errors_do_not_break_push(tmp_path):
    history_file = tmp_path / "voltage_history.json"
    raw_corrupt = "{corrupt-retained-data"
    history_file.write_text(raw_corrupt, encoding="utf-8")

    # Failed read must NOT overwrite the existing history file
    assert record_voltage_sample(220.0, 1797450000.0, data_dir=str(tmp_path)) is None
    assert history_file.read_text(encoding="utf-8") == raw_corrupt

    # Live voltage without avg_voltage must use live label, not stabilization average label
    event_up_ts = datetime.datetime(2026, 10, 9, 9, 23, tzinfo=KYIV_TZ).timestamp()
    mock_state = {
        "secret_key": "valid_key",
        "status": "down",
        "went_down_at": event_up_ts - 600,
        "quiet_status": "active",
        "quiet_mode": "auto",
    }
    sent_messages = []
    with (
        patch("app.main.DATA_DIR", str(tmp_path)),
        patch("app.main.state", mock_state),
        patch("app.main.load_state", new=AsyncMock()),
        patch("app.main.save_state", new=AsyncMock()) as mock_save,
        patch("app.main.log_event", new=AsyncMock()),
        patch("app.main.broadcast_state_update", new=AsyncMock()),
        patch(
            "app.main.record_voltage_sample_async",
            side_effect=OSError("disk lock unwritable"),
        ),
        patch(
            "app.main._safe_send_telegram",
            side_effect=lambda msg: sent_messages.append(msg),
        ),
        patch("app.main._safe_send_push_notification", new=AsyncMock()),
        patch("app.light_service.get_deviation_info", return_value=""),
        patch("app.light_service.get_next_scheduled_event", return_value=None),
        patch("app.light_service.get_config", return_value={"ui": {"text": {}}}),
    ):
        resp = client.get("/api/push/valid_key?voltage=231.2")

    assert resp.status_code == 200
    assert mock_state["status"] == "up"
    assert "last_voltage_v" not in mock_state
    mock_save.assert_awaited_once()
    assert len(sent_messages) == 1
    assert "✅ Напруга в нормі: 231 В" in sent_messages[0]
    assert "Середня напруга" not in sent_messages[0]


def test_unfloored_voltage_now_time_captures_post_boundary_recovery_sample(tmp_path):
    target_date = datetime.date(2026, 12, 16)
    floored_now = datetime.datetime(2026, 12, 16, 14, 20, 0, tzinfo=KYIV_TZ)
    unfloored_now = datetime.datetime(2026, 12, 16, 14, 25, 10, tzinfo=KYIV_TZ)
    record_voltage_sample(226.4, unfloored_now.timestamp(), data_dir=str(tmp_path))

    with patch("app.reports.daily.DATA_DIR", str(tmp_path)):
        caption_with_unfloored, *_ = build_report_caption(
            target_date,
            5 * 3600,
            1 * 3600,
            [True] * 48,
            floored_now,
            is_final=False,
            voltage_now_time=unfloored_now,
        )

    assert "Оновлено: 14:20" in caption_with_unfloored
    assert "✅ Напруга в нормі (10 хв): ~226 В" in caption_with_unfloored


def test_voltage_reports_round_fractional_values_to_whole_volts(tmp_path):
    target_date = datetime.date(2026, 12, 17)
    now_live = datetime.datetime(2026, 12, 17, 10, 40, 0, tzinfo=KYIV_TZ)
    sample_time = datetime.datetime(2026, 12, 17, 10, 47, 8, tzinfo=KYIV_TZ)

    record_voltage_sample(
        209.3,
        datetime.datetime(2026, 12, 17, 6, 55, 0, tzinfo=KYIV_TZ).timestamp(),
        data_dir=str(tmp_path),
    )
    record_voltage_sample(
        228.1,
        datetime.datetime(2026, 12, 17, 7, 11, 0, tzinfo=KYIV_TZ).timestamp(),
        data_dir=str(tmp_path),
    )
    record_voltage_sample(215.3, sample_time.timestamp(), data_dir=str(tmp_path))

    with patch("app.reports.daily.DATA_DIR", str(tmp_path)):
        caption_live, *_ = build_report_caption(
            target_date,
            7 * 3600 + 12 * 60,
            3 * 3600 + 28 * 60,
            [True] * 48,
            now_live,
            is_final=False,
            voltage_now_time=sample_time,
        )
        caption_final, *_ = build_report_caption(
            target_date,
            18 * 3600,
            6 * 3600,
            [True] * 48,
            sample_time,
            is_final=True,
            voltage_now_time=sample_time,
        )

    assert "✅ Напруга в нормі (10 хв): ~215 В" in caption_live
    assert (
        "✅ <b>Напруга в нормі:</b> сер. 218 В (мін. 209 В — макс. 228 В)"
        in caption_final
    )

    with (
        patch("app.light_service.get_deviation_info", return_value=""),
        patch("app.light_service.get_next_scheduled_event", return_value=None),
        patch("app.light_service.get_config", return_value={"ui": {"text": {}}}),
    ):
        msg_avg = format_event_message(
            True,
            sample_time.timestamp(),
            sample_time.timestamp() - 3600,
            avg_voltage=216.1,
            live_voltage=215.3,
        )
        msg_live = format_event_message(
            True,
            sample_time.timestamp(),
            sample_time.timestamp() - 3600,
            avg_voltage=None,
            live_voltage=215.3,
        )

    assert "✅ Напруга в нормі: 216 В" in msg_avg
    assert "✅ Напруга в нормі: 215 В" in msg_live


@pytest.mark.parametrize(
    ("raw_v", "expected_icon", "expected_label", "expected_line"),
    [
        (105.0, "✴️", "Напруга критична", "✴️ Напруга критична: 105 В"),
        (169.0, "✴️", "Напруга критична", "✴️ Напруга критична: 169 В"),
        (169.6, "⚠️", "Напруга нижче норми", "⚠️ Напруга нижче норми: 170 В"),
        (170.0, "⚠️", "Напруга нижче норми", "⚠️ Напруга нижче норми: 170 В"),
        (206.0, "⚠️", "Напруга нижче норми", "⚠️ Напруга нижче норми: 206 В"),
        (206.6, "✅", "Напруга в нормі", "✅ Напруга в нормі: 207 В"),
        (207.0, "✅", "Напруга в нормі", "✅ Напруга в нормі: 207 В"),
        (220.0, "✅", "Напруга в нормі", "✅ Напруга в нормі: 220 В"),
        (253.0, "✅", "Напруга в нормі", "✅ Напруга в нормі: 253 В"),
        (253.4, "✅", "Напруга в нормі", "✅ Напруга в нормі: 253 В"),
        (254.0, "⚠️", "Напруга вище норми", "⚠️ Напруга вище норми: 254 В"),
        (265.0, "⚠️", "Напруга вище норми", "⚠️ Напруга вище норми: 265 В"),
        (265.4, "⚠️", "Напруга вище норми", "⚠️ Напруга вище норми: 265 В"),
        (265.5, "✴️", "Напруга критична", "✴️ Напруга критична: 266 В"),
        (292.0, "✴️", "Напруга критична", "✴️ Напруга критична: 292 В"),
    ],
)
def test_voltage_status_thresholds_and_rounding_boundaries(
    raw_v, expected_icon, expected_label, expected_line
):
    assert get_voltage_status(raw_v) == (expected_icon, expected_label)
    assert format_voltage_status_line(raw_v) == expected_line

    event_ts = datetime.datetime(2026, 12, 18, 10, 0, tzinfo=KYIV_TZ).timestamp()
    with (
        patch("app.light_service.get_deviation_info", return_value=""),
        patch("app.light_service.get_next_scheduled_event", return_value=None),
        patch("app.light_service.get_config", return_value={"ui": {"text": {}}}),
    ):
        msg = format_event_message(True, event_ts, event_ts - 1800, avg_voltage=raw_v)
    assert expected_line in msg


def test_format_event_message_preserves_custom_voltage_template():
    event_ts = datetime.datetime(2026, 12, 18, 10, 0, tzinfo=KYIV_TZ).timestamp()
    custom_cfg = {
        "ui": {"text": {"avg_voltage_up": "🔌 Власна напруга: {voltage} В ({status})"}}
    }
    with (
        patch("app.light_service.get_deviation_info", return_value=""),
        patch("app.light_service.get_next_scheduled_event", return_value=None),
        patch("app.light_service.get_config", return_value=custom_cfg),
    ):
        msg = format_event_message(True, event_ts, event_ts - 1800, avg_voltage=220.0)
    assert "🔌 Власна напруга: 220 В (Напруга в нормі)" in msg


@pytest.mark.parametrize(
    ("samples", "expected_live_line", "expected_final_prefix"),
    [
        (
            [212.0, 224.0],
            "✅ Напруга в нормі (10 хв): ~218 В",
            "✅ <b>Напруга в нормі:</b> сер. 218 В (мін. 212 В — макс. 224 В)",
        ),
        (
            [188.0, 192.0],
            "⚠️ Напруга нижче норми (10 хв): ~190 В",
            "⚠️ <b>Напруга нижче норми:</b> сер. 190 В (мін. 188 В — макс. 192 В)",
        ),
        (
            [258.0, 262.0],
            "⚠️ Напруга вище норми (10 хв): ~260 В",
            "⚠️ <b>Напруга вище норми:</b> сер. 260 В (мін. 258 В — макс. 262 В)",
        ),
        (
            [190.0, 260.0],
            "✅ Напруга в нормі (10 хв): ~225 В",
            "⚠️ <b>Напруга нестабільна:</b> сер. 225 В (мін. 190 В — макс. 260 В)",
        ),
        (
            [150.0, 220.0],
            "⚠️ Напруга нижче норми (10 хв): ~185 В",
            "✴️ <b>Напруга критична:</b> сер. 185 В (мін. 150 В — макс. 220 В)",
        ),
    ],
)
def test_daily_and_live_reports_reflect_all_voltage_statuses(
    tmp_path, samples, expected_live_line, expected_final_prefix
):
    target_date = datetime.date(2026, 12, 18)
    now_live = datetime.datetime(2026, 12, 18, 12, 0, 0, tzinfo=KYIV_TZ)

    for idx, voltage in enumerate(samples):
        ts = datetime.datetime(
            2026, 12, 18, 11, 55 + idx, 0, tzinfo=KYIV_TZ
        ).timestamp()
        record_voltage_sample(voltage, ts, data_dir=str(tmp_path))

    with patch("app.reports.daily.DATA_DIR", str(tmp_path)):
        caption_live, *_ = build_report_caption(
            target_date, 5 * 3600, 1 * 3600, [True] * 48, now_live, is_final=False
        )
        caption_final, *_ = build_report_caption(
            target_date, 20 * 3600, 4 * 3600, [True] * 48, now_live, is_final=True
        )

    assert expected_live_line in caption_live
    assert expected_final_prefix in caption_final


@pytest.mark.parametrize(
    ("min_v", "max_v", "avg_v", "expected"),
    [
        (207.0, 253.0, 225.0, ("✅", "Напруга в нормі")),
        (170.0, 250.0, 210.0, ("⚠️", "Напруга нижче норми")),
        (210.0, 265.0, 235.0, ("⚠️", "Напруга вище норми")),
        (170.0, 265.0, 220.0, ("⚠️", "Напруга нестабільна")),
        (169.0, 230.0, 200.0, ("✴️", "Напруга критична")),
        (215.0, 266.0, 230.0, ("✴️", "Напруга критична")),
    ],
)
def test_get_daily_voltage_status_all_variants(min_v, max_v, avg_v, expected):
    assert get_daily_voltage_status(min_v, max_v, avg_v) == expected
