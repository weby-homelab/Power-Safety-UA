import asyncio
import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

from app.parser_service import (
    GITHUB_URL,
    _is_private_host,
    extract_github,
    extract_yasno,
    fetch_github,
    has_schedule_changed,
    update_local_schedules,
)

KYIV_TZ = ZoneInfo("Europe/Kyiv")


class TestSSRFBlocklist:
    """Test SSRF protection for custom URLs."""

    def test_localhost_blocked(self):
        assert _is_private_host("localhost") is True
        assert _is_private_host("127.0.0.1") is True

    def test_private_ranges_blocked(self):
        assert _is_private_host("10.0.0.1") is True
        assert _is_private_host("192.168.1.1") is True
        assert _is_private_host("172.16.0.1") is True
        assert _is_private_host("169.254.169.254") is True

    def test_ipv6_private_blocked(self):
        assert _is_private_host("::1") is True

    def test_public_domain_allowed(self):
        assert _is_private_host("example.com") is False
        assert _is_private_host("google.com") is False

    def test_public_ip_allowed(self):
        assert _is_private_host("8.8.8.8") is False

    def test_zero_ip_private(self):
        assert _is_private_host("0.0.0.0") is True

    def test_link_local_ipv6_blocked(self):
        assert _is_private_host("fe80::1") is True

    def test_unique_local_ipv6_blocked(self):
        assert _is_private_host("fc00::1") is True

    def test_invalid_hostname_blocked(self):
        assert _is_private_host("invalid-hostname-that-wont-resolve.invalid") is True


class TestScheduleParserFixes:
    def test_github_url_uses_uapowerguardkit_org(self):
        assert (
            GITHUB_URL
            == "https://raw.githubusercontent.com/uapowerguardkit/outage-data-ua/main/data/{region}.json"
        )

    def test_extract_github_empty_all_yes_preset_returns_pending(self):
        now = datetime.now(KYIV_TZ)
        today_ts = int(
            now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        )
        today_str = now.strftime("%Y-%m-%d")
        tomorrow_str = (now + timedelta(days=1)).strftime("%Y-%m-%d")
        day_after_str = (now + timedelta(days=2)).strftime("%Y-%m-%d")

        all_yes_day = {str(h): "yes" for h in range(1, 25)}
        fact_day = {str(h): ("no" if h == 1 else "yes") for h in range(1, 25)}
        payload = {
            "fact": {"data": {str(today_ts): {"GPV36.1": fact_day}}},
            "preset": {"data": {"GPV36.1": {str(d): all_yes_day for d in range(1, 8)}}},
        }
        cfg = {"settings": {"groups": ["GPV36.1"]}}

        parsed = extract_github(payload, cfg)
        assert parsed["GPV36.1"][today_str]["status"] == "normal"
        assert parsed["GPV36.1"][today_str]["slots"][:2] == [False, False]
        assert parsed["GPV36.1"][tomorrow_str] == {"slots": None, "status": "pending"}
        assert parsed["GPV36.1"][day_after_str] == {"slots": None, "status": "pending"}

    def test_extract_github_real_preset_fallback_preserved(self):
        now = datetime.now(KYIV_TZ)
        tomorrow = now + timedelta(days=1)
        tomorrow_str = tomorrow.strftime("%Y-%m-%d")
        tomorrow_weekday = str(tomorrow.isoweekday())

        preset_day = {str(h): ("no" if h == 2 else "yes") for h in range(1, 25)}
        payload = {
            "fact": {"data": {}},
            "preset": {"data": {"GPV1.1": {tomorrow_weekday: preset_day}}},
        }
        cfg = {"settings": {"groups": ["GPV1.1"]}}

        parsed = extract_github(payload, cfg)
        assert parsed["GPV1.1"][tomorrow_str]["status"] == "normal"
        assert parsed["GPV1.1"][tomorrow_str]["slots"][2:4] == [False, False]

    def test_has_schedule_changed_ignores_new_pending_or_all_on_rollover(self):
        old = {
            "yasno": {
                "GPV36.1": {"2026-12-19": {"slots": [False, True], "status": "normal"}}
            }
        }
        new_pending = {
            "yasno": {
                "GPV36.1": {
                    "2026-12-19": {"slots": [False, True], "status": "normal"},
                    "2026-12-20": {"slots": None, "status": "pending"},
                }
            }
        }
        new_all_on = {
            "yasno": {
                "GPV36.1": {
                    "2026-12-19": {"slots": [False, True], "status": "normal"},
                    "2026-12-21": {"slots": [True, True], "status": "normal"},
                }
            }
        }
        assert has_schedule_changed(old, new_pending) is False
        assert has_schedule_changed(old, new_all_on) is False

    def test_has_schedule_changed_detects_new_outage_and_emergency_transitions(self):
        old = {
            "yasno": {
                "GPV36.1": {
                    "2026-12-19": {"slots": [False, True], "status": "normal"},
                    "2026-12-20": {"slots": None, "status": "pending"},
                }
            }
        }
        new_outage = {
            "yasno": {
                "GPV36.1": {
                    "2026-12-19": {"slots": [False, True], "status": "normal"},
                    "2026-12-20": {"slots": None, "status": "pending"},
                    "2026-12-21": {"slots": [True, False], "status": "normal"},
                }
            }
        }
        new_emergency = {
            "yasno": {
                "GPV36.1": {
                    "2026-12-19": {"slots": [False, True], "status": "normal"},
                    "2026-12-20": {"slots": None, "status": "emergency"},
                }
            }
        }
        assert has_schedule_changed(old, new_outage) is True
        assert has_schedule_changed(old, new_emergency) is True

    def test_update_local_schedules_refreshes_today_but_preserves_past_history(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        now = datetime.now(KYIV_TZ)
        today_str = now.strftime("%Y-%m-%d")
        yesterday_str = (now - timedelta(days=1)).strftime("%Y-%m-%d")

        cfg_path = tmp_path / "config.json"
        out_path = tmp_path / "last_schedules.json"
        hist_path = tmp_path / "schedule_history.json"

        cfg = {
            "settings": {"groups": ["GPV36.1"], "region": "kyiv"},
            "sources": {
                "yasno": {"enabled": True, "region_id": "25", "dso_id": "902"},
                "github": {"enabled": True},
            },
            "advanced": {"data_sources": {"priority": "yasno"}},
        }
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        old_past = [False] * 4 + [True] * 44
        old_today = [False] * 8 + [True] * 40
        hist_path.write_text(
            json.dumps(
                {yesterday_str: {"slots": old_past}, today_str: {"slots": old_today}}
            ),
            encoding="utf-8",
        )

        fresh_today_yasno = {
            "36.1": {
                "today": {
                    "date": f"{today_str}T00:00:00+02:00",
                    "status": "ScheduleApplies",
                    "slots": [
                        {"start": 0, "end": 60, "type": "Definite"},
                        {"start": 60, "end": 1440, "type": "NotPlanned"},
                    ],
                },
                "tomorrow": {
                    "date": f"{(now + timedelta(days=1)).strftime('%Y-%m-%d')}T00:00:00+02:00",
                    "status": "WaitingForSchedule",
                    "slots": [],
                },
            }
        }
        gh_yesterday_ts = int(
            (now - timedelta(days=1))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
        fresh_github = {
            "fact": {
                "data": {
                    str(gh_yesterday_ts): {
                        "GPV36.1": {str(h): "yes" for h in range(1, 25)}
                    }
                }
            },
            "preset": {"data": {}},
        }

        with (
            patch(
                "app.parser_service.fetch_yasno",
                new=AsyncMock(return_value=fresh_today_yasno),
            ),
            patch(
                "app.parser_service.fetch_github",
                new=AsyncMock(return_value=fresh_github),
            ),
            patch("app.parser_service.fetch_custom", new=AsyncMock(return_value=None)),
        ):
            ok, _ = asyncio.run(update_local_schedules(str(cfg_path), str(out_path)))

        assert ok is True
        history = json.loads(hist_path.read_text(encoding="utf-8"))
        assert history[yesterday_str]["slots"] == old_past
        assert history[today_str]["slots"] == [False, False] + [True] * 46

    def test_sync_schedules_records_success_metric_for_local_parsing(self, tmp_path):
        from app import light_service

        mock_metric = MagicMock()
        with (
            patch.object(light_service, "SCHEDULE_API_URL", ""),
            patch.object(light_service, "DATA_DIR", str(tmp_path)),
            patch.object(
                light_service, "SCHEDULE_FILE", str(tmp_path / "last_schedules.json")
            ),
            patch.object(
                light_service,
                "update_local_schedules",
                new=AsyncMock(return_value=(True, False)),
            ),
            patch.object(light_service, "schedule_syncs_total", mock_metric),
        ):
            asyncio.run(light_service.sync_schedules())

        mock_metric.labels.assert_called_once_with(status="success")
        mock_metric.labels.return_value.inc.assert_called_once()

    def test_fetch_github_skips_empty_or_invalid_region(self):
        client = MagicMock()
        client.get = AsyncMock()
        for region in ("", "   ", "../etc/passwd", "kyiv/bad"):
            cfg = {
                "sources": {"github": {"enabled": True}},
                "settings": {"region": region},
            }
            result = asyncio.run(fetch_github(client, cfg))
            assert result is None
        client.get.assert_not_called()

    def test_extract_yasno_parses_dnipro_group_format(self):
        today_iso = (
            datetime.now(KYIV_TZ)
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .isoformat()
        )
        today_str = datetime.now(KYIV_TZ).strftime("%Y-%m-%d")
        payload = {
            "1.1": {
                "today": {
                    "date": today_iso,
                    "status": "ScheduleApplies",
                    "slots": [
                        {"start": 0, "end": 60, "type": "Definite"},
                        {"start": 60, "end": 1440, "type": "NotPlanned"},
                    ],
                }
            }
        }
        cfg = {"settings": {"groups": ["1.1"]}}
        parsed = extract_yasno(payload, cfg)
        assert parsed["1.1"][today_str]["status"] == "normal"
        assert parsed["1.1"][today_str]["slots"][:3] == [False, False, True]
