import structlog
from concurrent.futures import ThreadPoolExecutor
import time
import json
import asyncio
from typing import Optional
from app.models import AppState
import os
import secrets
import datetime
from zoneinfo import ZoneInfo
import requests
import subprocess
import sys
import re
import hashlib
import math
from dotenv import load_dotenv

from app.locations import (
    ALERT_LOCATIONS,
    DEFAULT_ALERT_LOCATION,
    DISABLED_ALERT_LOCATION,
    normalize_alert_location_key,
)
from app.parser_service import update_local_schedules
from app.reports.common import (
    ALERT_TYPE_RED,
    ALERT_TYPE_YELLOW,
)
from app.reports.visual import (
    ALERT_CLEAR_ICON,
    ALERT_CRITICAL_ICON,
    ALERT_WARNING_ICON,
    PLAN_ICON,  # noqa: F401
    POWER_DOWN_ICON,  # noqa: F401
    POWER_UP_ICON,  # noqa: F401
)
from app.metrics import (
    loop_restarts_total,
    loop_health,
    telegram_messages_total,
    telegram_errors_total,
    schedule_syncs_total,
    air_raid_alerts_total,
    report_generation_errors,
)
from app.reports.delivery_state import (
    is_daily_final_delivered,
    is_weekly_delivered,
)
from app.voltage_service import (
    format_voltage_status_line,
    format_voltage_value,
    get_voltage_status,
    normalize_grid_voltage,
)

# Load environment variables
load_dotenv()

# --- Configuration ---
DATA_DIR = os.environ.get("DATA_DIR", "data")
os.makedirs(DATA_DIR, exist_ok=True)


from app.config_runtime import get_config  # noqa: E402
from app.telegram_client import TelegramClient  # noqa: E402


def get_admin_chat_id():
    cfg = get_config()
    return str(cfg.get("settings", {}).get("admin_chat_id", ""))


def get_safety_net_timeout():
    cfg = get_config()
    return int(cfg.get("settings", {}).get("safety_net_timeout", 35))


def get_push_interval():
    cfg = get_config()
    return int(cfg.get("settings", {}).get("push_interval", 30))


def create_backup(label="manual"):
    """Creates a backup of the current configuration and state."""
    backup_dir = os.path.join(DATA_DIR, "backups")
    os.makedirs(backup_dir, exist_ok=True)

    timestamp = datetime.datetime.now(KYIV_TZ).strftime("%Y%m%d_%H%M%S")
    backup_name = f"backup_{timestamp}_{label}.json"
    backup_path = os.path.join(backup_dir, backup_name)

    config = get_config()
    # We also include state for safety
    state_copy = StorageUtils.load_json_sync(STATE_FILE, default={})

    backup_data = {
        "timestamp": time.time(),
        "date_str": datetime.datetime.now(KYIV_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "label": label,
        "config": config,
        "state": state_copy,
    }

    StorageUtils.save_json_sync(backup_path, backup_data)

    # Cleanup old backups (keep last 10)
    try:
        backups = sorted(
            [
                f
                for f in os.listdir(backup_dir)
                if f.startswith("backup_") and f.endswith(".json")
            ]
        )
        if len(backups) > 10:
            for b in backups[:-10]:
                os.remove(os.path.join(backup_dir, b))
    except Exception:
        pass

    return backup_name


def list_backups():
    backup_dir = os.path.join(DATA_DIR, "backups")
    if not os.path.exists(backup_dir):
        return []
    res = []
    for f in sorted(os.listdir(backup_dir), reverse=True):
        if f.startswith("backup_") and f.endswith(".json"):
            path = os.path.join(backup_dir, f)
            data = StorageUtils.load_json_sync(path)
            if data:
                res.append(
                    {
                        "filename": f,
                        "date": data.get("date_str"),
                        "label": data.get("label", "unknown"),
                    }
                )
    return res


def restore_backup(filename):
    safe_name = os.path.basename(filename)
    if safe_name != filename or ".." in safe_name or not safe_name:
        return False, "Invalid backup filename"
    backup_path = os.path.join(DATA_DIR, "backups", safe_name)
    if not os.path.exists(backup_path):
        return False, "Backup not found"

    try:
        data = StorageUtils.load_json_sync(backup_path)
        if not data:
            return False, "Failed to load backup"

        # 1. Backup current config as "pre_restore" just in case
        create_backup("pre_restore")

        # 2. Restore config
        data_dir = os.environ.get("DATA_DIR", ".")
        config_path = os.path.join(data_dir, "config.json")
        StorageUtils.save_json_sync(config_path, data["config"])

        # 3. Restore state if available
        if "state" in data:
            StorageUtils.save_json_sync(STATE_FILE, data["state"])

        return True, "Success"
    except Exception as e:
        return False, str(e)


def prune_old_data():
    """Removes old events and schedule history based on retention settings."""
    try:
        cfg = get_config()
        retention = cfg.get("advanced", {}).get("retention", {})
        log_days = retention.get("event_log_days", 30)
        sched_days = retention.get("schedule_history_days", 14)

        now = time.time()

        # 1. Prune event_log.json
        logs = StorageUtils.load_json_sync(EVENT_LOG_FILE, default=None)
        if logs:
            cutoff = now - (log_days * 86400)
            new_logs = [item for item in logs if item.get("timestamp", 0) > cutoff]
            if len(new_logs) < len(logs):
                StorageUtils.save_json_sync(EVENT_LOG_FILE, new_logs)
                logger.info(f"Pruned {len(logs) - len(new_logs)} old events.")

        # 2. Prune schedule_history.json
        history = StorageUtils.load_json_sync(HISTORY_FILE, default=None)
        if history:
            cutoff_date = (
                datetime.datetime.now(KYIV_TZ) - datetime.timedelta(days=sched_days)
            ).strftime("%Y-%m-%d")
            new_history = {d: v for d, v in history.items() if d >= cutoff_date}
            if len(new_history) < len(history):
                StorageUtils.save_json_sync(HISTORY_FILE, new_history)
                logger.info(
                    f"Pruned {len(history) - len(new_history)} old schedule records."
                )
    except Exception as e:
        logger.error(f"Error during data pruning: {e}")


def get_advanced_setting(section, key, default=None):
    cfg = get_config()
    val = cfg.get("advanced", {}).get(section, {}).get(key, default)
    if isinstance(default, bool) and isinstance(val, str):
        if val.lower() in ("false", "0", "no"):
            return False
        if val.lower() in ("true", "1", "yes"):
            return True
    return val


def get_telegram_token():
    cfg = get_config()
    token = cfg.get("settings", {}).get("telegram_bot_token")
    if token and "*" not in token and "..." not in token:
        return token
    return os.environ.get("TELEGRAM_BOT_TOKEN")


def get_telegram_channel_id_cfg():
    cfg = get_config()
    return (
        cfg.get("settings", {}).get("telegram_channel_id")
        or os.environ.get("TELEGRAM_CHANNEL_ID")
        or os.environ.get("TELEGRAM_CHAT_ID")
    )


PORT = 8889
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="save-safety")
# SECRET_KEY handled in state
STATE_FILE = os.path.join(DATA_DIR, "power_monitor_state.json")
STATE_LOCK_FILE = os.path.join(DATA_DIR, "power_monitor_state.lock")
SCHEDULE_FILE = os.path.join(DATA_DIR, "last_schedules.json")

from app.storage import SafeStateContextAsync, StorageUtils  # noqa: E402

logger = structlog.get_logger(__name__)


state_mgr = SafeStateContextAsync(STATE_LOCK_FILE)

HISTORY_FILE = os.path.join(DATA_DIR, "schedule_history.json")
EVENT_LOG_FILE = os.path.join(DATA_DIR, "event_log.json")
WORKER_HEARTBEAT_FILE = os.path.join(DATA_DIR, "worker_heartbeat")
_last_heartbeat_time = 0.0


def update_worker_heartbeat(force: bool = False) -> None:
    """Updates the worker heartbeat file timestamp to indicate worker liveness."""
    global _last_heartbeat_time
    now = time.time()
    if force or (now - _last_heartbeat_time >= 15.0):
        _last_heartbeat_time = now
        try:
            with open(WORKER_HEARTBEAT_FILE, "w", encoding="utf-8") as f:
                f.write(f"{now}\n")
        except Exception as e:
            logger.debug("worker_heartbeat_update_failed", error=str(e))


SCHEDULE_API_URL = os.environ.get("SCHEDULE_API_URL", "")
ALERTS_API_URL = os.environ.get(
    "ALERTS_API_URL", "https://ubilling.net.ua/aerialalerts/"
)
TYPED_ALERTS_API_URL = os.environ.get(
    "TYPED_ALERTS_API_URL",
    "https://api.alerts.in.ua/v3/alerts/active.json",
)
JAAM_ALERTS_API_URL = os.environ.get(
    "JAAM_ALERTS_API_URL", "https://jaam.net.ua/alerts_statuses_v1.json"
)


def get_timezone():
    try:
        config_path = os.path.join(DATA_DIR, "config.json")
        if not os.path.exists(config_path):
            config_path = "config.json"

        if os.path.exists(config_path):
            with open(config_path, "r") as f:
                cfg = json.load(f)
                tz_name = cfg.get("settings", {}).get("timezone", "Europe/Kyiv")
                return ZoneInfo(tz_name)
    except Exception:
        pass
    return ZoneInfo("Europe/Kyiv")


KYIV_TZ = get_timezone()

# --- State Management ---
state = {
    "status": "unknown",  # up, down, unknown
    "last_seen": 0,
    "went_down_at": 0,
    "came_up_at": 0,
    "secret_key": None,
    "alert_status": "clear",  # clear, warning, active
    "alert_type": "clear",  # clear, yellow, red
    "alert_types": [],
    "alert_city": False,
    "alert_region": False,
    "quiet_mode": "auto",  # auto, forced_on, forced_off
    "quiet_status": "active",  # active, quiet
    "pending_confirmation": False,
    "safety_net_pending": False,  # New: tracking safety net message
    "safety_net_sent_at": 0,  # New: tracking when safety net was sent
    "safety_net_triggered_for": 0,  # New: tracking last_seen to avoid re-triggering
    "muted_until": 0,  # New: for "Technical Failure" mute
    "stability_start": time.time(),
    "admin_token": None,
    "last_schedule_hash": None,
}


def trigger_daily_report_update(is_final=False, date_str=None):
    """
    Triggers the generation and update of the daily report chart.
    Runs asynchronously to not block the main thread.
    Uses a lock file to prevent concurrent executions and excessive triggering.
    """

    def run_script():
        lock_file = os.path.join(DATA_DIR, "daily_report.lock")
        try:
            # 1. Check for cooldown/lock
            now = time.time()
            try:
                # Atomic creation of lock file to prevent race conditions
                fd = os.open(lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(str(os.getpid()))
            except FileExistsError:
                # If file exists, check if it's stale
                try:
                    mtime = os.path.getmtime(lock_file)
                    if (now - mtime) < 15:
                        return
                    os.utime(lock_file, (now, now))
                except Exception:
                    pass

            logger.info(
                f"Triggering daily report update (is_final={is_final}, date_str={date_str})..."
            )
            # Use absolute paths
            base_dir = os.path.dirname(os.path.abspath(__file__))
            python_exec = sys.executable

            args = [python_exec, "-m", "app.generate_daily_report"]
            if is_final:
                args.append("--final")
            if date_str:
                args.append(date_str)

            subprocess.run(
                args,
                check=True,
                cwd=os.path.dirname(base_dir),
            )

        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to trigger daily report (exit {e.returncode}): {e}")
            if is_final:
                report_generation_errors.labels(report_type="daily_final").inc()
        except Exception as e:
            logger.error(f"Failed to trigger daily report: {e}")
            if is_final:
                report_generation_errors.labels(report_type="daily_final").inc()
        finally:
            # Note: We don't necessarily delete the lock file to keep it as a cooldown marker
            pass

    _executor.submit(run_script)


def trigger_text_report_update():
    """
    Triggers the generation and update of the text schedule report in Telegram.
    """

    def run_script():
        lock_file = os.path.join(DATA_DIR, "text_report.lock")
        try:
            now = time.time()
            try:
                # Atomic creation
                fd = os.open(lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(str(os.getpid()))
            except FileExistsError:
                try:
                    if (now - os.path.getmtime(lock_file)) < 15:
                        return
                    os.utime(lock_file, (now, now))
                except Exception:
                    pass

            logger.info("Triggering text report update...")
            base_dir = os.path.dirname(os.path.abspath(__file__))
            python_exec = sys.executable

            subprocess.run(
                [python_exec, "-m", "app.generate_text_report"],
                check=True,
                cwd=os.path.dirname(base_dir),
            )
        except Exception as e:
            logger.error(f"Failed to trigger text report: {e}")

    _executor.submit(run_script)


def trigger_weekly_report_update():
    """
    Triggers the generation of the weekly report chart for the web.
    """

    def run_script():
        lock_file = os.path.join(DATA_DIR, "weekly_report.lock")
        try:
            now = time.time()
            try:
                # Atomic creation
                fd = os.open(lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(str(os.getpid()))
            except FileExistsError:
                try:
                    if (now - os.path.getmtime(lock_file)) < 15:
                        return
                    os.utime(lock_file, (now, now))
                except Exception:
                    pass

            logger.info("Triggering weekly report update...")
            base_dir = os.path.dirname(os.path.abspath(__file__))
            python_exec = sys.executable

            output_path = os.path.join(DATA_DIR, "static", "weekly.png")

            # Ensure the directory exists
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            subprocess.run(
                [
                    python_exec,
                    "-m",
                    "app.generate_weekly_report",
                    "--output",
                    output_path,
                    "--no-send",
                ],
                check=True,
                cwd=os.path.dirname(base_dir),
            )
        except Exception as e:
            logger.error(f"Failed to trigger weekly report: {e}")

    _executor.submit(run_script)


async def log_event(event_type, timestamp):
    """
    Logs an event (up/down) to a JSON file for historical analysis.
    """
    try:
        entry = {
            "timestamp": timestamp,
            "event": event_type,
            "date_str": datetime.datetime.fromtimestamp(timestamp, KYIV_TZ).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
        }

        async with state_mgr:
            logs = await StorageUtils.load_json_async(EVENT_LOG_FILE, default=[])
            if not isinstance(logs, list):
                logs = []

            logs.append(entry)
            if len(logs) > 1000:
                logs = logs[-1000:]

            await StorageUtils.save_json_async(EVENT_LOG_FILE, logs)

    except Exception as e:
        logger.error(f"Failed to log event: {e}")

    # Immediately trigger report updates to reflect live status
    trigger_daily_report_update()
    trigger_weekly_report_update()


async def load_state():
    global state
    async with state_mgr:
        saved_state = await StorageUtils.load_json_async(STATE_FILE, default={})
        if not saved_state:
            logger.info(
                f"Warning: load_state loaded empty state from {STATE_FILE}. Status will be unknown."
            )

        if saved_state:
            state.update(saved_state)

        try:
            validated_state = AppState(**state).model_dump(exclude_unset=False)
            state.update(validated_state)
        except Exception as e:
            logger.error(f"State validation error: {e}")

    if not state.get("secret_key"):
        env_key = os.environ.get("SECRET_KEY")
        if env_key:
            state["secret_key"] = env_key
        else:
            logger.warning(
                "SECRET_KEY fallback: env SECRET_KEY not set. "
                "With --workers > 1 each worker will generate a DIFFERENT secret_key, "
                "causing random 403 errors on push/confirm endpoints. "
                "Set SECRET_KEY in .env or docker secrets."
            )
            state["secret_key"] = secrets.token_urlsafe(16)

    if not state.get("admin_token"):
        async with state_mgr:
            state["admin_token"] = secrets.token_urlsafe(16)
            await save_state()
            token = state["admin_token"]
            token_fp = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
            banner = (
                "\n"
                + "=" * 72
                + "\n"
                + "  Power-Safety-UA: Перший запуск — токен адміна успішно згенеровано.\n"
                + f"  Відбиток токена (fingerprint): sha256:{token_fp}\n"
                + "  Для безпечного доступу скопіюйте токен із файлу стану:\n"
                + "  data/power_monitor_state.json (поле 'admin_token')\n"
                + "  та використовуйте форму входу на сторінці /admin.\n"
                + "=" * 72
                + "\n"
            )
            print(banner, flush=True)
            logger.info(
                "first_run_admin_token_generated",
                token_fingerprint=f"sha256:{token_fp}",
            )

    if not state.get("push_settings"):
        state["push_settings"] = {}


async def save_state():
    async with state_mgr:
        return await StorageUtils.save_json_async(STATE_FILE, state)


def get_current_time():
    # Returns local time timestamp
    return time.time()


def format_duration(seconds, lang="ua"):
    d = int(seconds // 86400)
    h = int((seconds % 86400) // 3600)
    m = int((seconds % 3600) // 60)
    parts = []
    if lang == "en":
        if d > 0:
            parts.append(f"{d}d")
            if h > 0:
                parts.append(f"{h}h")
        else:
            if h > 0:
                parts.append(f"{h}h")
        if m > 0:
            parts.append(f"{m}m")
        return " ".join(parts) if parts else "0m"
    else:
        if d > 0:
            parts.append(f"{d}д")
            if h > 0:
                parts.append(f"{h} год")
        else:
            if h > 0:
                parts.append(f"{h} г")
        if m > 0:
            parts.append(f"{m} хв")
        return " ".join(parts) if parts else "0 хв"


def get_best_source_internal(data, date_str):
    """Internal helper to find source with slots or fallback to emergency."""
    cfg = get_config()
    priority_order = ["yasno", "github"]
    user_priority = (
        cfg.get("advanced", {}).get("data_sources", {}).get("priority", "yasno")
    )

    if user_priority in ["yasno", "github"]:
        priority_order = [user_priority] + [
            s for s in priority_order if s != user_priority
        ]
    elif user_priority == "custom":
        priority_order = ["custom", "yasno", "github"]

    # 1. First Pass: Try to find any source with actual slots (following priority)
    for s_name in priority_order:
        src = data.get(s_name)
        if not src:
            continue
        group_keys = list(src.keys())
        if not group_keys:
            continue
        group_key = group_keys[0]
        day_data = src[group_key].get(date_str)
        if day_data and day_data.get("slots"):
            # Use this source. is_emergency is True ONLY if THIS source says so.
            return src, (day_data.get("status") == "emergency")

    # 2. Second Pass: If no slots found, find any source with emergency status
    for s_name in priority_order:
        src = data.get(s_name)
        if not src:
            continue
        group_keys = list(src.keys())
        if not group_keys:
            continue
        group_key = group_keys[0]
        day_data = src[group_key].get(date_str)
        if day_data and day_data.get("status") == "emergency":
            return src, True

    return None, False


def get_next_scheduled_event(event_time, look_for_light):
    """
    Finds the next scheduled transition to the target state.
    look_for_light: True if looking for next ON, False for next OFF.
    """
    try:
        if not os.path.exists(SCHEDULE_FILE):
            return None
        with open(SCHEDULE_FILE, "r") as f:
            data = json.load(f)

        now_dt = datetime.datetime.fromtimestamp(event_time, KYIV_TZ)
        today_str = now_dt.strftime("%Y-%m-%d")
        tomorrow_str = (now_dt + datetime.timedelta(days=1)).strftime("%Y-%m-%d")

        source, is_emergency = get_best_source_internal(data, today_str)
        if not source:
            return None

        group_key = list(source.keys())[0]
        schedule_data = source[group_key]

        if today_str not in schedule_data or not schedule_data[today_str].get("slots"):
            return None

        # Build 48-hour slot list
        slots = list(schedule_data[today_str]["slots"])
        tomorrow_data = schedule_data.get(tomorrow_str)
        if (
            tomorrow_data
            and isinstance(tomorrow_data, dict)
            and tomorrow_data.get("slots")
        ):
            slots.extend(tomorrow_data["slots"])
        else:
            has_tomorrow_slots = False
            for s_name in ["yasno", "github", "custom"]:
                other_src = data.get(s_name)
                if not other_src or not isinstance(other_src, dict):
                    continue
                for g_key in other_src:
                    g_days = other_src[g_key]
                    if (
                        isinstance(g_days, dict)
                        and tomorrow_str in g_days
                        and g_days[tomorrow_str].get("slots")
                    ):
                        slots.extend(g_days[tomorrow_str]["slots"])
                        has_tomorrow_slots = True
                        break
                if has_tomorrow_slots:
                    break
            if not has_tomorrow_slots:
                slots.extend([slots[-1]] * 48)

        current_slot_idx = (now_dt.hour * 2) + (1 if now_dt.minute >= 30 else 0)

        target_idx = -1

        # Search for transition (prefer point where it *starts* being look_for_light)
        for i in range(current_slot_idx + 1, len(slots)):
            if slots[i] == look_for_light:
                # If we are currently in that state according to schedule, we look for NEXT block
                if i > 0 and slots[i - 1] != look_for_light:
                    target_idx = i
                    break

        # Fallback search
        if target_idx == -1:
            if slots[current_slot_idx] != look_for_light:
                for i in range(current_slot_idx + 1, len(slots)):
                    if slots[i] == look_for_light:
                        target_idx = i
                        break

        if target_idx == -1:
            return None

        # Find end of that block
        end_idx = len(slots)
        for i in range(target_idx + 1, len(slots)):
            if slots[i] != look_for_light:
                end_idx = i
                break

        def idx_to_hm(idx):
            rem = idx % 48
            h = rem // 2
            m = 30 if rem % 2 else 0
            return f"{h:02d}:{m:02d}"

        start_t = idx_to_hm(target_idx)
        end_t = idx_to_hm(end_idx)

        # Calculate time until start_t
        days_offset = target_idx // 48
        rem_idx = target_idx % 48

        target_dt = now_dt.replace(
            hour=rem_idx // 2,
            minute=(30 if rem_idx % 2 else 0),
            second=0,
            microsecond=0,
        )
        if days_offset > 0:
            target_dt += datetime.timedelta(days=days_offset)

        diff_sec = (target_dt - now_dt).total_seconds()
        if diff_sec < 0:
            diff_sec = 0

        return {"time_left_sec": diff_sec, "interval": f"{start_t}-{end_t}"}
    except Exception as e:
        logger.error(f"Error in get_next_scheduled_event: {e}")
        return None


def _slot_value(value):
    """Schedule slot as bool, or None when the slot is unknown."""
    return value if isinstance(value, bool) else None


def _load_schedule_timeline(now_dt):
    """
    Returns (day_start_dt, slots): 96 half-hour slots for today and tomorrow
    (True = light on, False = scheduled outage, None = unknown), or None when
    today's schedule is missing or emergency (scheduled times are not valid then).
    """
    if not os.path.exists(SCHEDULE_FILE):
        return None
    with open(SCHEDULE_FILE, "r") as f:
        data = json.load(f)

    today_str = now_dt.strftime("%Y-%m-%d")
    tomorrow_str = (now_dt + datetime.timedelta(days=1)).strftime("%Y-%m-%d")

    source, is_emergency = get_best_source_internal(data, today_str)
    if not source or is_emergency:
        return None
    group_key = list(source.keys())[0]
    today_slots = (source[group_key].get(today_str) or {}).get("slots")
    if not today_slots:
        return None
    slots = [_slot_value(v) for v in list(today_slots)[:48]]
    slots += [None] * (48 - len(slots))

    t_source, t_emergency = get_best_source_internal(data, tomorrow_str)
    t_slots = None
    if t_source and not t_emergency:
        t_key = list(t_source.keys())[0]
        t_slots = (t_source[t_key].get(tomorrow_str) or {}).get("slots")
    if t_slots:
        tail = [_slot_value(v) for v in list(t_slots)[:48]]
        slots += tail + [None] * (48 - len(tail))
    else:
        slots += [None] * 48

    day_start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return day_start, slots


def get_upcoming_schedule_transitions(now_ts, horizon_sec):
    """
    Scheduled light transitions starting within (now, now + horizon_sec].
    Each item: {"at": ts, "is_up": bool, "start": datetime, "end": datetime|None}.
    "end" is None when the block runs past the known schedule.
    """
    now_dt = datetime.datetime.fromtimestamp(now_ts, KYIV_TZ)
    timeline = _load_schedule_timeline(now_dt)
    if not timeline:
        return []
    day_start, slots = timeline

    def slot_dt(idx):
        days, rem = divmod(idx, 48)
        base = day_start + datetime.timedelta(days=days)
        return base.replace(hour=rem // 2, minute=30 if rem % 2 else 0)

    result = []
    for i in range(1, len(slots)):
        prev, cur = slots[i - 1], slots[i]
        if prev is None or cur is None or prev == cur:
            continue
        start_dt = slot_dt(i)
        at = start_dt.timestamp()
        if at <= now_ts:
            continue
        if at - now_ts > horizon_sec:
            break
        end_dt = None
        for j in range(i + 1, len(slots)):
            if slots[j] != cur:
                if slots[j] is not None:
                    end_dt = slot_dt(j)
                break
        result.append({"at": at, "is_up": cur, "start": start_dt, "end": end_dt})
    return result


def format_block_duration(seconds):
    total_min = int(round(seconds / 60))
    d, rem = divmod(total_min, 24 * 60)
    h, m = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d} д")
    if h:
        parts.append(f"{h} год")
    if m:
        parts.append(f"{m} хв")
    return " ".join(parts) if parts else "0 хв"


def format_schedule_reminder(transition, minutes_left):
    cfg = get_config()
    txt = cfg.get("ui", {}).get("text", {})
    if transition["is_up"]:
        header = txt.get("reminder_up", "Через {minutes} хв планове увімкнення світла")
        icon = txt.get("reminder_up_icon", "💡")
    else:
        header = txt.get("reminder_down", "Через {minutes} хв планове відключення")
        icon = txt.get("reminder_down_icon", "🔦")

    start_dt = transition["start"]
    end_dt = transition.get("end")
    start_t = start_dt.strftime("%H:%M")
    if end_dt is not None:
        dur = format_block_duration((end_dt - start_dt).total_seconds())
        interval = f"{icon} {start_t} — {end_dt.strftime('%H:%M')} ({dur})"
    else:
        interval = f"{icon} з {start_t}"
    return f"{header.format(minutes=minutes_left)}\n{interval}"


def get_schedule_reminder_settings():
    notif = get_config().get("advanced", {}).get("notifications", {})

    def as_bool(value, default):
        if value is None:
            return default
        return str(value).lower() not in ("false", "0", "no", "")

    enabled = as_bool(notif.get("telegram_schedule_reminders"), False)
    autodelete = as_bool(notif.get("schedule_reminder_autodelete"), True)
    try:
        lead = int(notif.get("schedule_reminder_minutes", 15))
    except (TypeError, ValueError):
        lead = 15
    return enabled, max(1, min(lead, 180)), autodelete


def _reminder_chat_id():
    if "PYTEST_CURRENT_TEST" in os.environ:
        return get_admin_chat_id()
    return get_telegram_channel_id_cfg()


# Give up deleting a reminder this long after its scheduled time
# (message already gone, bot lost rights, Telegram outage, ...).
REMINDER_DELETE_GRACE_SEC = 3600


async def cleanup_schedule_reminders(now_ts):
    """Deletes reminders whose scheduled event has happened (or the light already switched)."""
    pending = state.get("schedule_reminder_messages")
    if not isinstance(pending, list) or not pending:
        return 0
    token = get_telegram_token()
    keep, deleted = [], 0
    for item in pending:
        try:
            at = float(item.get("at", 0))
            target = "up" if item.get("is_up") else "down"
            if now_ts < at and state.get("status") != target:
                keep.append(item)
                continue
            ok = False
            if token and item.get("chat_id") and item.get("message_id"):
                client = TelegramClient(token, item["chat_id"])
                ok = await asyncio.to_thread(client.delete_message, item["message_id"])
            if ok:
                deleted += 1
            elif now_ts < at + REMINDER_DELETE_GRACE_SEC:
                keep.append(item)
        except Exception as e:
            logger.error(f"Schedule reminder cleanup error: {e}")
    if len(keep) != len(pending):
        state["schedule_reminder_messages"] = keep
        await save_state()
    return deleted


async def check_schedule_reminders(now_ts=None):
    """Telegram reminder N minutes before each scheduled outage and power return."""
    now_ts = time.time() if now_ts is None else now_ts
    enabled, lead, autodelete = get_schedule_reminder_settings()

    # Runs even when reminders are switched off, so nothing is left behind.
    await cleanup_schedule_reminders(now_ts)

    if not enabled:
        return []
    if state.get("quiet_mode") == "forced_on":
        return []

    try:
        transitions = get_upcoming_schedule_transitions(now_ts, lead * 60)
    except Exception as e:
        logger.error(f"Schedule reminder error: {e}")
        return []

    sent = state.get("schedule_reminders_sent")
    if not isinstance(sent, dict):
        sent = {}
    sent = {k: v for k, v in sent.items() if v >= now_ts - 86400}

    token, chat_id = get_telegram_token(), _reminder_chat_id()
    pending = list(state.get("schedule_reminder_messages") or [])

    messages = []
    for tr in transitions:
        key = f"{tr['start'].strftime('%Y-%m-%dT%H:%M')}|{'up' if tr['is_up'] else 'down'}"
        if key in sent:
            continue
        # Light is already in the target state: the reminder would be noise.
        if state.get("status") == ("up" if tr["is_up"] else "down"):
            continue
        if not token or not chat_id:
            logger.info("Telegram configuration missing (TOKEN or CHAT_ID)")
            break
        minutes_left = max(1, math.ceil((tr["at"] - now_ts) / 60))
        msg = format_schedule_reminder(tr, minutes_left)
        client = TelegramClient(token, chat_id)
        message_id = await asyncio.to_thread(client.send_message, msg, silent=False)
        sent[key] = tr["at"]
        messages.append(msg)
        if message_id:
            telegram_messages_total.labels(type="channel").inc()
            if autodelete:
                pending.append(
                    {
                        "chat_id": str(chat_id),
                        "message_id": message_id,
                        "at": tr["at"],
                        "is_up": tr["is_up"],
                    }
                )
        else:
            telegram_errors_total.inc()
        logger.info("schedule_reminder_sent", key=key, minutes_left=minutes_left)

    if messages or sent != state.get("schedule_reminders_sent"):
        state["schedule_reminders_sent"] = sent
        state["schedule_reminder_messages"] = pending
        await save_state()
    return messages


def format_event_message(
    is_up, event_time, prev_event_time, avg_voltage=None, live_voltage=None
):
    time_str = datetime.datetime.fromtimestamp(event_time, KYIV_TZ).strftime("%H:%M")
    cfg = get_config()
    txt = cfg.get("ui", {}).get("text", {})

    if is_up:
        header = txt.get("event_up", "🟢 <b>{time} Світло з'явилося</b>").format(
            time=time_str
        )
        duration_prefix = txt.get("dur_prefix_up", "❌ не було")
        wait_prefix = txt.get("next_prefix_down", "🗓 Вимкнення через")
        look_for_light = False  # Next we wait for OFF
    else:
        header = txt.get("event_down", "🔴  <b>{time} Світло зникло</b>").format(
            time=time_str
        )
        duration_prefix = txt.get("dur_prefix_down", "💡 Воно було")
        wait_prefix = txt.get("next_prefix_up", "🗓  Очікуємо через")
        look_for_light = True  # Next we wait for ON

    # 1. Deviation
    dev_msg = get_deviation_info(event_time, is_up)
    dev_line = ""
    if dev_msg:
        m = re.search(
            r"(?:Увімкнули|Вимкнули)\s+(раніше|пізніше)\s+на\s+(.+)$", dev_msg
        )
        if m:
            timing = m.group(1)
            value = m.group(2)
            dev_line = txt.get("dev_shift", "⌛ На {value} {timing} графіка").format(
                value=value, timing=timing
            )
        elif "точно за графіком" in dev_msg:
            dev_line = txt.get("dev_exact", "⌛ Точно за графіком")

    # 2. Previous Duration
    if (
        prev_event_time is not None
        and prev_event_time > 0
        and prev_event_time <= event_time
    ):
        dur_sec = max(0, int(event_time - prev_event_time))
        dur_str = format_duration(dur_sec)
    else:
        dur_str = "невідомо"
        if prev_event_time is not None and prev_event_time > event_time:
            logger.warning(
                "invalid_event_duration",
                event_time=event_time,
                prev_event_time=prev_event_time,
                diff_sec=event_time - prev_event_time,
            )
    dur_line = f"{duration_prefix} {dur_str}"

    avg_voltage_line = ""
    if is_up:
        normalized_avg = normalize_grid_voltage(avg_voltage)
        normalized_live = normalize_grid_voltage(live_voltage)
        voltage_value = (
            normalized_avg if normalized_avg is not None else normalized_live
        )
        text_key = "avg_voltage_up" if normalized_avg is not None else "live_voltage_up"
        if voltage_value is not None:
            custom_template = txt.get(text_key)
            if custom_template:
                icon, status = get_voltage_status(voltage_value)
                avg_voltage_line = custom_template.format(
                    voltage=format_voltage_value(voltage_value),
                    icon=icon,
                    status=status,
                )
            else:
                avg_voltage_line = format_voltage_status_line(voltage_value)

    # 3. Next event and Interval
    next_info = get_next_scheduled_event(event_time, look_for_light)
    wait_line = ""
    interval_line = ""
    if next_info:
        wait_sec = next_info["time_left_sec"]
        if wait_sec < 60:
            wait_dur = "менше хвилини"
        else:
            wait_dur = format_duration(wait_sec)

        wait_line = f"{wait_prefix} ~ {wait_dur}"
        interval_line = f"⏱ ({next_info['interval']})"
    else:
        if is_up:
            wait_line = "🗓 Відключення не плануються"
        else:
            wait_line = f"{wait_prefix} невідомий час"

    msg = f"{header}\n"
    if dev_line:
        msg += f"{dev_line}\n"
    msg += f"{dur_line}\n"
    if avg_voltage_line:
        msg += f"{avg_voltage_line}\n"

    msg += f"{wait_line}"
    if interval_line:
        msg += f",\n{interval_line}"

    return msg.strip()


def get_schedule_context(lang="ua"):
    try:
        if not os.path.exists(SCHEDULE_FILE):
            return (
                None,
                None,
                "Unknown" if lang == "en" else "Невідомо",
                None,
                False,
            )
        with open(SCHEDULE_FILE, "r") as f:
            data = json.load(f)

        now = datetime.datetime.now(KYIV_TZ)
        today_str = now.strftime("%Y-%m-%d")
        tomorrow_str = (now + datetime.timedelta(days=1)).strftime("%Y-%m-%d")

        source, is_emergency = get_best_source_internal(data, today_str)
        if not source:
            return (None, None, "Unknown" if lang == "en" else "Невідомо", None, False)

        group_key = list(source.keys())[0]
        schedule_data = source[group_key]

        if today_str not in schedule_data or not schedule_data[today_str].get("slots"):
            if is_emergency:
                return (
                    None,
                    None,
                    "⚠️ Emergency outages" if lang == "en" else "⚠️ Екстрені відключення",
                    None,
                    True,
                )
            return (
                None,
                None,
                "No schedule" if lang == "en" else "Графік відсутній",
                None,
                False,
            )

        slots = list(schedule_data[today_str]["slots"])
        has_tomorrow = False
        if tomorrow_str in schedule_data and schedule_data[tomorrow_str].get("slots"):
            slots.extend(schedule_data[tomorrow_str]["slots"])
            has_tomorrow = True
        else:
            for s_name in ["yasno", "github", "custom"]:
                other_src = data.get(s_name)
                if not other_src or not isinstance(other_src, dict):
                    continue
                for g_key in other_src:
                    g_days = other_src[g_key]
                    if (
                        isinstance(g_days, dict)
                        and tomorrow_str in g_days
                        and g_days[tomorrow_str].get("slots")
                    ):
                        slots.extend(g_days[tomorrow_str]["slots"])
                        has_tomorrow = True
                        break
                if has_tomorrow:
                    break
            if not has_tomorrow:
                slots.extend([slots[-1]] * 48)

        current_slot_idx = (now.hour * 2) + (1 if now.minute >= 30 else 0)
        is_light_now = slots[current_slot_idx]

        end_idx = len(slots)
        for i in range(current_slot_idx + 1, len(slots)):
            if slots[i] != is_light_now:
                end_idx = i
                break

        def format_idx_to_time(idx):
            if idx >= 96:
                if is_light_now:
                    return (
                        "no outages scheduled"
                        if lang == "en"
                        else "відключення не плануються"
                    )
                else:
                    return (
                        "no outages scheduled"
                        if has_tomorrow
                        else ("unknown time" if lang == "en" else "невідомий час")
                    )
            day_offset = idx // 48
            rem_idx = idx % 48
            h = rem_idx // 2
            m = 30 if rem_idx % 2 else 0
            if day_offset == 0:
                return f"{h:02d}:{m:02d}"
            elif day_offset == 1:
                if h == 0 and m == 0:
                    return "24:00"
                if lang == "en":
                    return f"tomorrow at {h:02d}:{m:02d}"
                else:
                    return f"завтра о {h:02d}:{m:02d}"
            return "day after tomorrow" if lang == "en" else "післязавтра"

        t_end = format_idx_to_time(end_idx)
        next_start_idx = end_idx
        next_duration = None

        if next_start_idx < len(slots):
            if next_start_idx >= 48 and not has_tomorrow:
                if is_light_now:
                    next_range = (
                        "no outages scheduled"
                        if lang == "en"
                        else "відключення не плануються"
                    )
                else:
                    next_range = "unknown time" if lang == "en" else "невідомий час"
            else:
                next_end_idx = len(slots)
                for i in range(next_start_idx + 1, len(slots)):
                    if slots[i] == is_light_now:
                        next_end_idx = i
                        break
                ns_t = format_idx_to_time(next_start_idx)
                ne_t = format_idx_to_time(next_end_idx)

                if next_start_idx >= 96 or (
                    next_start_idx >= 48 and next_end_idx >= 96 and is_light_now
                ):
                    if is_light_now:
                        next_range = (
                            "no outages scheduled"
                            if lang == "en"
                            else "відключення не плануються"
                        )
                    else:
                        next_range = (
                            "no outages scheduled"
                            if (has_tomorrow and lang == "en")
                            else (
                                "відключення не плануються"
                                if has_tomorrow
                                else (
                                    "unknown time" if lang == "en" else "невідомий час"
                                )
                            )
                        )
                else:
                    next_range = f"{ns_t} - {ne_t}"

                dur_h = (next_end_idx - next_start_idx) * 0.5
                next_duration = f"{dur_h:g}"
                if lang == "ua":
                    next_duration = next_duration.replace(".", ",")
        else:
            if is_light_now:
                next_range = (
                    "no outages scheduled"
                    if lang == "en"
                    else "відключення не плануються"
                )
            else:
                next_range = (
                    "no outages scheduled"
                    if (has_tomorrow and lang == "en")
                    else (
                        "відключення не плануються"
                        if has_tomorrow
                        else ("unknown time" if lang == "en" else "невідомий час")
                    )
                )

        return (is_light_now, t_end, next_range, next_duration, is_emergency)
    except Exception as e:
        logger.error(f"Schedule error: {e}")
        return (None, None, "Error" if lang == "en" else "Помилка", None, False)


def send_telegram(message):
    token = get_telegram_token()
    chat_id = (
        get_admin_chat_id()
        if "PYTEST_CURRENT_TEST" in os.environ
        else get_telegram_channel_id_cfg()
    )
    if not token or not chat_id:
        logger.info("Telegram configuration missing (TOKEN or CHAT_ID)")
        return
    token_masked = token[:5] + "..." + token[-5:]
    logger.debug(f"DEBUG: Sending telegram message to {chat_id} via bot {token_masked}")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": message, "parse_mode": "HTML"}
    try:
        r = requests.post(url, json=payload, timeout=5)
        if r.status_code != 200:
            err_msg = r.text.replace(token, "[REDACTED_TOKEN]")
            logger.error(f"Telegram API Error (Status {r.status_code}): {err_msg}")
            telegram_errors_total.inc()
        else:
            telegram_messages_total.labels(type="channel").inc()
    except Exception as e:
        err_str = str(e).replace(token, "[REDACTED_TOKEN]")
        logger.error(f"Failed to send Telegram message: {err_str}")
        telegram_errors_total.inc()


def send_admin_confirmation(timestamp):
    token = get_telegram_token()
    msg = "⚠️ Зафіксовано втрату зв'язку! Режим 'Інформаційний спокій' активний. Це вимкнення світла чи збій обладнання?"
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": get_admin_chat_id(),
        "text": msg,
        "parse_mode": "HTML",
        "reply_markup": {
            "inline_keyboard": [
                [
                    {
                        "text": "⚡ Світло зникло",
                        "callback_data": f"confirm_down_{timestamp}",
                    },
                    {
                        "text": "Збій / Роботи",
                        "callback_data": f"ignore_down_{timestamp}",
                    },
                ]
            ]
        },
    }
    try:
        requests.post(url, json=payload, timeout=5)
    except Exception as e:
        logger.error(f"Failed to send admin confirmation: {e}")


def send_safety_net_admin(timestamp):
    token = get_telegram_token()
    msg = "🚨 <b>SAFETY NET: ВТРАТА ПУША!</b>\n\nВже 35 сек немає зв'язку. Що сталося?"
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": get_admin_chat_id(),
        "text": msg,
        "parse_mode": "HTML",
        "reply_markup": {
            "inline_keyboard": [
                [
                    {
                        "text": "⚡ Світло зникло?",
                        "callback_data": f"sn_down_{timestamp}",
                    },
                    {
                        "text": "Технічний збій?",
                        "callback_data": f"sn_tech_{timestamp}",
                    },
                ],
                [{"text": "Не знаю!", "callback_data": f"sn_dontknow_{timestamp}"}],
            ]
        },
    }
    try:
        requests.post(url, json=payload, timeout=5)
    except Exception as e:
        logger.error(f"Failed to send safety net admin: {e}")


def get_deviation_info(event_time, is_up, lang="ua"):
    try:
        if not os.path.exists(SCHEDULE_FILE):
            return ""
        with open(SCHEDULE_FILE, "r") as f:
            data = json.load(f)
        dt = datetime.datetime.fromtimestamp(event_time, KYIV_TZ)
        date_str = dt.strftime("%Y-%m-%d")
        source, is_emergency = get_best_source_internal(data, date_str)
        if not source:
            return ""
        group_key = list(source.keys())[0]
        schedule_data = source[group_key]
        if date_str not in schedule_data or not schedule_data[date_str].get("slots"):
            return ""
        slots = schedule_data[date_str]["slots"]
        best_diff = 9999
        for i in range(49):
            state_before = slots[i - 1] if i > 0 else (not slots[0])
            state_after = slots[i] if i < 48 else slots[47]
            if state_before != state_after:
                transition_type = "up" if (not state_before and state_after) else "down"
                expected_type = "up" if is_up else "down"
                if transition_type == expected_type:
                    trans_h, trans_m = i // 2, (30 if i % 2 else 0)
                    trans_dt = dt.replace(
                        hour=trans_h, minute=trans_m, second=0, microsecond=0
                    )
                    diff = (dt - trans_dt).total_seconds() / 60
                    if abs(diff) < abs(best_diff):
                        best_diff = int(diff)
        if abs(best_diff) > 180:
            return ""
        abs_diff = abs(best_diff)
        h, m = abs_diff // 60, abs_diff % 60
        dur_parts = []
        if lang == "en":
            if h > 0:
                dur_parts.append(f"{h}h")
            if m > 0:
                dur_parts.append(f"{m}m")
            dur_str = " ".join(dur_parts) if dur_parts else "0m"
            action = "Powered ON" if is_up else "Powered OFF"
            timing = "later" if best_diff > 0 else "earlier"
            if best_diff == 0:
                return f"• {action} strictly on schedule"
            return f"• {action} {timing} by {dur_str}"
        else:
            if h > 0:
                dur_parts.append(f"{h} год")
            if m > 0:
                dur_parts.append(f"{m} хв")
            dur_str = " ".join(dur_parts) if dur_parts else "0 хв"
            action = "Увімкнули" if is_up else "Вимкнули"
            timing = "пізніше" if best_diff > 0 else "раніше"
            if best_diff == 0:
                return f"• {action} точно за графіком"
            return f"• {action} {timing} на {dur_str}"
    except Exception as e:
        logger.error(f"Error in deviation calc: {e}")
        return ""


def get_nearest_schedule_switch(event_time, target_is_up):
    try:
        if not os.path.exists(SCHEDULE_FILE):
            return None
        with open(SCHEDULE_FILE, "r") as f:
            data = json.load(f)
        dt = datetime.datetime.fromtimestamp(event_time, KYIV_TZ)
        date_str = dt.strftime("%Y-%m-%d")
        source, is_emergency = get_best_source_internal(data, date_str)
        if not source:
            return None
        group_key = list(source.keys())[0]
        schedule_data = source[group_key]
        if date_str not in schedule_data or not schedule_data[date_str].get("slots"):
            return None
        slots = schedule_data[date_str]["slots"]
        best_diff = 9999
        best_time_str = None
        for i in range(49):
            state_before = slots[i - 1] if i > 0 else slots[0]
            state_after = slots[i] if i < 48 else slots[47]
            if i == 0:
                state_before = not state_after
            if state_before != state_after:
                if state_after == target_is_up:
                    trans_h, trans_m = i // 2, (30 if i % 2 else 0)
                    trans_dt = dt.replace(
                        hour=trans_h, minute=trans_m, second=0, microsecond=0
                    )
                    diff = abs((dt - trans_dt).total_seconds())
                    if diff < best_diff:
                        best_diff = diff
                        best_time_str = f"{trans_h:02d}:{trans_m:02d}"
        if best_diff > 10800:
            return None
        return best_time_str
    except Exception:
        return None


def get_alert_location_key():
    """Return the configured air-raid alert location (sources.air_raid.location)."""
    try:
        cfg = get_config() or {}
        air_raid_cfg = cfg.get("sources", {}).get("air_raid", {})
        if not isinstance(air_raid_cfg, dict):
            return DEFAULT_ALERT_LOCATION
        return normalize_alert_location_key(
            air_raid_cfg.get("location", ""),
            enabled=air_raid_cfg.get("enabled", True),
        )
    except Exception:
        return DEFAULT_ALERT_LOCATION


def _alert_preset(location_key=None):
    key = location_key if location_key in ALERT_LOCATIONS else None
    return ALERT_LOCATIONS[key or get_alert_location_key()]


def _alert_location(record, preset=None):
    preset = preset or _alert_preset()
    location = (
        record.get("location_title")
        or record.get("location_name")
        or record.get("title")
        or record.get("n")
        or ""
    )
    location = re.sub(r"^[^\wА-Яа-яІіЇїЄєҐґ]+", "", str(location)).strip()
    normalized = location.lower().replace("обл.", "область")
    raion_uid = record.get("location_raion_uid") or record.get("lruid")
    location_uid = record.get("location_uid") or record.get("luid")
    location_oblast = record.get("location_oblast") or record.get("loi")

    if normalized in preset["city_names"]:
        return "city"
    if normalized in preset["city_hromada_names"] and (
        str(raion_uid) in preset["city_raion_uids"]
    ):
        return "city"
    if (
        record.get("t") == "o"
        and str(location_uid) in preset["region_uids"]
        and preset.get("oblast_alert_covers_city", False)
    ):
        return "city"
    if str(location_uid) in preset["city_uids"]:
        return "city"
    if str(location_oblast) in preset.get("city_loi", set()):
        return "city"
    if any(marker in normalized for marker in preset["region_names"]):
        return "region"

    # Compact Alerts.in.ua records can omit the display name. These identifiers
    # are only a fallback; named locations remain the primary classification.
    if str(location_uid) in preset["region_uids"]:
        return "region"
    if str(location_oblast) in preset["region_loi"]:
        return "region"
    return None


def _is_explicit_alert(record):
    if record.get("al") in (1, 2):
        return True
    if record.get("at") in (1, 2):
        return True
    if (
        record.get("luid") is not None or record.get("location_uid") is not None
    ) and record.get("at") != 3:
        return True
    raw_text = " ".join(
        str(record.get(key, ""))
        for key in (
            "message",
            "m",
            "n",
            "alert_type",
            "reason_type",
            "severity",
        )
    ).lower()
    return any(
        marker in raw_text
        for marker in (
            "червон",
            "red",
            "🔴",
            "каб",
            "обстріл",
            "артилер",
            "ракет",
            "повітряна тривога",
            "air raid",
            "жовт",
            "yellow",
            "🟡",
            "підвищен",
        )
    )


def _alert_level(record):
    if record.get("f") is not None:
        return None
    if record.get("al") == 1:
        return ALERT_TYPE_YELLOW
    if record.get("al") == 2:
        return ALERT_TYPE_RED
    raw_text = " ".join(
        str(record.get(key, ""))
        for key in (
            "message",
            "m",
            "n",
            "alert_type",
            "reason_type",
            "severity",
        )
    ).lower()
    if any(
        marker in raw_text
        for marker in (
            "червон",
            "red",
            "🔴",
            "каб",
            "обстріл",
            "артилер",
            "ракет",
            "повітряна тривога",
            "air raid",
        )
    ):
        return ALERT_TYPE_RED
    if any(
        marker in raw_text
        for marker in (
            "жовт",
            "yellow",
            "🟡",
            "бпла",
            "дрон",
            "шахед",
            "шахід",
            "підвищен",
            "увага",
            "попереджен",
            "warning",
            "potential-threat",
        )
    ):
        return ALERT_TYPE_YELLOW
    if record.get("at") == 3:
        return ALERT_TYPE_YELLOW
    if record.get("at") in (1, 2):
        return ALERT_TYPE_RED
    if (
        record.get("luid") is not None
        or record.get("location_uid") is not None
        or record.get("loi") is not None
    ):
        return ALERT_TYPE_RED
    return None


def _is_explicit_yellow_alert(record):
    if record.get("al") == 1:
        return True
    raw_text = " ".join(
        str(record.get(key, ""))
        for key in (
            "message",
            "m",
            "n",
            "alert_type",
            "reason_type",
            "severity",
        )
    ).lower()
    return any(marker in raw_text for marker in ("жовт", "yellow", "🟡"))


def _alert_result(
    city=False,
    region=False,
    levels=None,
    location=None,
    source=None,
    explicit_yellow=False,
    preset=None,
):
    preset = preset or _alert_preset()
    levels = set(levels or [])
    types = [
        alert_type
        for alert_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED)
        if alert_type in levels
    ]
    effective_type = (
        ALERT_TYPE_RED
        if ALERT_TYPE_RED in levels
        else (ALERT_TYPE_YELLOW if ALERT_TYPE_YELLOW in levels else "clear")
    )
    status = {
        ALERT_TYPE_RED: "active",
        ALERT_TYPE_YELLOW: "warning",
        "clear": "clear",
    }[effective_type]
    if location is None:
        location = preset["label"] if city else "Тривоги немає"
    result = {
        "city": bool(city),
        "region": bool(region),
        "status": status,
        "type": effective_type,
        "types": types,
        "location": location,
        "area": preset["label"],
        "area_en": preset["label_en"],
        "location_key": preset["key"],
    }
    if source:
        result["source"] = source
    if explicit_yellow:
        result["explicit_yellow"] = True
    return result


def parse_typed_alerts(records, current_time=None, location_key=None):
    """Normalize Alerts.in.ua active records into dashboard-level states."""
    preset = _alert_preset(location_key)
    if not isinstance(records, list) or any(
        not isinstance(record, dict) for record in records
    ):
        return None
    if records and not any(
        any(
            key in record
            for key in (
                "location_title",
                "location_name",
                "title",
                "n",
                "location_uid",
                "luid",
            )
        )
        and (
            any(
                key in record
                for key in (
                    "message",
                    "m",
                    "alert_type",
                    "reason_type",
                    "severity",
                    "at",
                )
            )
            or any(marker in str(record.get("n", "")) for marker in ("🔴", "🟡"))
            or record.get("luid") is not None
        )
        for record in records
    ):
        return None

    now_ts = current_time if current_time is not None else time.time()
    now_s = int(now_ts - 1640000000)
    max_explicit_alert_age_sec = 12 * 3600  # 12 hours max valid official alert duration
    max_transient_alert_age_sec = (
        20 * 60
    )  # 20 minutes max valid operational notice duration

    city_levels = set()
    region_levels = set()
    city_explicit_yellow = False
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, dict):
            continue
        if record.get("f") is not None:
            continue
        # Filter out stale ghost records and expired transient notices
        s_val = record.get("s")
        if isinstance(s_val, (int, float)):
            age = now_s - s_val
            max_age = (
                max_explicit_alert_age_sec
                if _is_explicit_alert(record)
                else max_transient_alert_age_sec
            )
            if age > max_age or (s_val - now_s) > 3600:
                continue

        location_type = _alert_location(record, preset)
        alert_type = _alert_level(record)
        if location_type is None or alert_type is None:
            continue
        target = city_levels if location_type == "city" else region_levels
        target.add(alert_type)
        if location_type == "city" and _is_explicit_yellow_alert(record):
            city_explicit_yellow = True

    levels = set(city_levels)
    if ALERT_TYPE_RED in city_levels or ALERT_TYPE_YELLOW in city_levels:
        location = preset["label"]
    else:
        location = "Тривоги немає"
    return _alert_result(
        city=bool(city_levels),
        region=bool(region_levels),
        levels=levels,
        location=location,
        source="alerts.in.ua",
        explicit_yellow=city_explicit_yellow,
        preset=preset,
    )


def _first_state(states, keys):
    for key in keys:
        data = states.get(key)
        if data:
            return data
    return {}


def _disabled_alert_result():
    return {
        "city": False,
        "region": False,
        "status": "disabled",
        "type": "disabled",
        "types": [],
        "location": "Вимкнено",
        "area": "",
        "area_en": "",
        "location_key": DISABLED_ALERT_LOCATION,
        "enabled": False,
    }


def parse_alert_states(states, enabled_key, location_key=None):
    """Normalize legacy JAAM/Ubilling state maps as official red alerts."""
    if location_key == DISABLED_ALERT_LOCATION:
        return _disabled_alert_result()
    preset = _alert_preset(location_key)
    city_data = _first_state(states, preset["legacy_city_keys"])
    region_data = _first_state(states, preset["legacy_region_keys"])
    is_alert_city = bool(city_data.get(enabled_key, False))
    is_alert_region = bool(region_data.get(enabled_key, False))
    if not city_data and not preset.get("legacy_city_coverage", False):
        # The feed has no entry for this city, so "no alert" would be a guess.
        # Report unknown (keeps the current alert state) rather than a false
        # all-clear; the region flag is still informative.
        return {
            "city": False,
            "region": is_alert_region,
            "status": "unknown",
            "type": "unknown",
            "types": [],
            "location": "Невідомо",
            "area": preset["label"],
            "area_en": preset["label_en"],
            "location_key": preset["key"],
            "source": "legacy-alert-api",
        }
    levels = {ALERT_TYPE_RED} if is_alert_city else set()
    return _alert_result(
        city=is_alert_city,
        region=is_alert_region,
        levels=levels,
        location=preset["label"] if is_alert_city else "Тривоги немає",
        source="legacy-alert-api",
        preset=preset,
    )


def get_air_raid_alert():
    location_key = get_alert_location_key()
    if location_key == DISABLED_ALERT_LOCATION:
        return _disabled_alert_result()
    preset = ALERT_LOCATIONS[location_key]
    jaam_supported = bool(
        preset.get("jaam_city_coverage", preset.get("legacy_city_coverage", False))
    )
    try:
        response = requests.get(TYPED_ALERTS_API_URL, timeout=5)
        if response.status_code == 200:
            payload = response.json()
            if isinstance(payload, dict) and isinstance(payload.get("alerts"), list):
                result = parse_typed_alerts(
                    payload["alerts"], location_key=location_key
                )
                if result is not None:
                    # If typed feed did not detect city red alert:
                    # If typed feed has an explicit yellow alert, preserve it.
                    # Otherwise (if typed feed has no city alert, or only a transient notice),
                    # verify with JAAM when JAAM has dedicated city coverage.
                    if (
                        jaam_supported
                        and result.get("type") != ALERT_TYPE_RED
                        and not result.get("explicit_yellow")
                    ):
                        try:
                            jaam_resp = requests.get(JAAM_ALERTS_API_URL, timeout=3)
                            if jaam_resp.status_code == 200:
                                jaam_data = jaam_resp.json().get("states", {})
                                jaam_res = parse_alert_states(
                                    jaam_data, "enabled", location_key=location_key
                                )
                                if jaam_res["city"]:
                                    return jaam_res
                        except Exception as jaam_err:
                            logger.debug(f"Quick JAAM check skipped: {jaam_err}")
                    return result
    except Exception as e:
        logger.warning(f"Failed to fetch typed alerts from Alerts.in.ua: {e}")

    try:
        response = requests.get(JAAM_ALERTS_API_URL, timeout=5)
        if response.status_code == 200:
            payload = response.json()
            states = payload.get("states", {})
            if isinstance(states, dict):
                return parse_alert_states(states, "enabled", location_key=location_key)
    except Exception as e:
        logger.warning(f"Failed to fetch alerts from primary JAAM API: {e}")

    try:
        response = requests.get(ALERTS_API_URL, timeout=5)
        if response.status_code == 200:
            payload = response.json()
            states = payload.get("states", {})
            if isinstance(states, dict):
                return parse_alert_states(states, "alertnow", location_key=location_key)
    except Exception as e:
        logger.error(f"Error fetching alerts from fallback Ubilling API: {e}")
    return {
        "city": False,
        "region": False,
        "status": "unknown",
        "type": "unknown",
        "types": [],
        "location": "Невідомо",
        "area": preset["label"],
        "area_en": preset["label_en"],
        "location_key": location_key,
    }


def format_air_raid_start_message(alert_type, time_str, location):
    level_label = (
        "ЧЕРВОНИЙ РІВЕНЬ НЕБЕЗПЕКИ"
        if alert_type == ALERT_TYPE_RED
        else "ЖОВТИЙ РІВЕНЬ ПОПЕРЕДЖЕННЯ"
    )
    level_icon = (
        ALERT_CRITICAL_ICON if alert_type == ALERT_TYPE_RED else ALERT_WARNING_ICON
    )
    return f"{level_icon} <b>{time_str} {level_label}! {location}</b>"


def format_level_names(types_set):
    labels = []
    if ALERT_TYPE_YELLOW in types_set:
        labels.append("жовтий рівень")
    if ALERT_TYPE_RED in types_set:
        labels.append("червоний рівень")
    return ", ".join(labels)


def format_air_raid_clear_message(cleared_types, time_str, duration_str=""):
    labels_str = format_level_names(cleared_types)
    level_text = f" ({labels_str})" if labels_str else ""
    return (
        f"{ALERT_CLEAR_ICON} <b>{time_str} ВІДБІЙ ТРИВОГИ{level_text}</b>{duration_str}"
    )


def _last_typed_alert_events(log_data):
    """Return last events for explicit levels only; legacy events stay fallback-only."""
    last_events = {}
    for item in reversed(log_data if isinstance(log_data, list) else []):
        if not isinstance(item, dict):
            continue
        alert_type = item.get("alert_type")
        if alert_type not in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED):
            continue
        if alert_type not in last_events:
            last_events[alert_type] = item.get("event")
    return last_events


def _open_alert_entries_in_history(log_data):
    """Return open alert levels mapped to their latest active metadata.

    Mirrors app.reports.common.get_alert_intervals: events are ordered by
    timestamp and legacy entries without ``alert_type`` count as red.
    """
    open_entries = {}
    events = [
        item
        for item in (log_data if isinstance(log_data, list) else [])
        if isinstance(item, dict)
        and isinstance(item.get("timestamp"), (int, float))
        and item.get("event") in ("active", "clear")
    ]
    for item in sorted(events, key=lambda item: item["timestamp"]):
        alert_type = item.get("alert_type", ALERT_TYPE_RED)
        if alert_type not in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED):
            continue
        if item["event"] == "active":
            open_entries[alert_type] = {
                "timestamp": item["timestamp"],
                "location": item.get("location"),
            }
        else:
            open_entries.pop(alert_type, None)
    return open_entries


def _open_alert_types_in_history(log_data):
    """Return alert levels left open in history, read the way reports read it."""
    return set(_open_alert_entries_in_history(log_data).keys())


def _typed_alert_history_sync_types(active_types, last_events):
    """Return levels whose explicit history must be reconciled with live state."""
    return {
        alert_type
        for alert_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED)
        if (alert_type in active_types and last_events.get(alert_type) != "active")
        or (alert_type not in active_types and last_events.get(alert_type) == "active")
    }


def _get_or_recover_alert_start_time(alert_type, state_dict, log_data):
    """
    Recover start time for a specific alert level.
    Priority:
    1. latest unmatched typed `active` event for that level in air_raid_log.json;
    2. safe legacy field only when its meaning is unambiguous;
    3. unknown duration (None) if the true per-level start cannot be proven.
    """
    start_times = state_dict.get("alert_start_times")
    if isinstance(start_times, dict):
        st = start_times.get(alert_type)
        if isinstance(st, (int, float)) and st > 0:
            return float(st)

    # 1. Search air_raid_log.json backwards
    if isinstance(log_data, list):
        for item in reversed(log_data):
            if not isinstance(item, dict):
                continue
            if item.get("alert_type") == alert_type:
                ev = item.get("event")
                if ev == "active":
                    ts = item.get("timestamp")
                    if isinstance(ts, (int, float)) and ts > 0:
                        return float(ts)
                elif ev == "clear":
                    # Latest event for this level was clear, so no unmatched active event
                    break

    # 2. Check legacy field state["alert_start_time"]
    legacy_start = state_dict.get("alert_start_time")
    if isinstance(legacy_start, (int, float)) and legacy_start > 0:
        stored_types = state_dict.get("alert_types", [])
        if isinstance(stored_types, str):
            stored_types = [stored_types]
        if stored_types == [alert_type] or (
            not stored_types and state_dict.get("alert_type") == alert_type
        ):
            return float(legacy_start)

    # 3. Cannot be proven
    return None


async def update_quiet_status():
    async with state_mgr:
        q_mode = state.get("quiet_mode", "auto")
        old_status = state.get("quiet_status", "active")
        is_eligible = check_quiet_mode_eligibility()
        new_status = (
            "quiet"
            if q_mode == "forced_on"
            else (
                "active"
                if q_mode == "forced_off"
                else ("quiet" if is_eligible else "active")
            )
        )
        if new_status != old_status:
            state["quiet_status"] = new_status
            if new_status == "quiet":
                state["stability_start"] = time.time()
                # CLEANUP: When entering quiet mode, remove active reports from channel
                logger.info("Entering Quiet Mode. Cleaning up active reports...")

                def run_cleanup():
                    try:
                        base_dir = os.path.dirname(os.path.abspath(__file__))
                        python_exec = sys.executable
                        subprocess.run(
                            [
                                python_exec,
                                "-m",
                                "app.generate_text_report",
                                "--cleanup",
                            ],
                            cwd=os.path.dirname(base_dir),
                        )
                    except Exception:
                        pass

                _executor.submit(run_cleanup)
            else:

                def trigger_report():
                    try:
                        base_dir = os.path.dirname(os.path.abspath(__file__))
                        python_exec = sys.executable

                        time.sleep(2)
                        subprocess.run(
                            [
                                python_exec,
                                "-m",
                                "app.generate_text_report",
                                "--force-new",
                            ],
                            check=True,
                            cwd=os.path.dirname(base_dir),
                        )
                    except Exception as e:
                        logger.error(f"Failed to trigger text report: {e}")
                        report_generation_errors.labels(report_type="text").inc()

                _executor.submit(trigger_report)
            await save_state()
            logger.info(f"Quiet mode status updated to: {new_status}")


async def _check_safety_net_trigger(current_time, last_seen):
    safety_net_timeout = get_safety_net_timeout()
    if (
        (current_time - last_seen) > safety_net_timeout
        and not state.get("safety_net_pending")
        and state.get("safety_net_triggered_for") != last_seen
    ):
        if (current_time - last_seen) < 180:
            state["safety_net_pending"] = True
            state["safety_net_sent_at"] = current_time
            state["safety_net_triggered_for"] = last_seen
            await save_state()
            _executor.submit(
                send_safety_net_admin,
                current_time,
            )


OUTAGE_THRESHOLD_SEC = 180
_startup_reconciled = False


async def reconcile_startup_state(current_time: Optional[float] = None) -> bool:
    """Process-start reconciliation state machine for power monitor.
    Ensures service/worker restart does not create artificial outage or fake restoration events.
    """
    global _startup_reconciled
    if _startup_reconciled:
        return False
    _startup_reconciled = True

    async with state_mgr:
        await load_state()
        now = get_current_time() if current_time is None else current_time
        last_seen = state.get("last_seen", 0.0)
        status = state.get("status", "unknown")

        if status == "up" and (now - last_seen) > OUTAGE_THRESHOLD_SEC:
            logger.info(
                "startup_reconciliation_stale_power",
                prev_status=status,
                last_seen=last_seen,
                current_time=now,
                diff=now - last_seen,
                action="transition_to_unknown",
            )
            state["status"] = "unknown"
            state["safety_net_pending"] = False
            state["went_down_at"] = 0.0
            state["startup_reconciliation"] = True
            await save_state()
            return True
        elif status == "down":
            logger.info(
                "startup_reconciliation_confirmed_down",
                status="down",
                went_down_at=state.get("went_down_at", 0.0),
            )
        elif status == "up":
            logger.info(
                "startup_reconciliation_rapid_reboot",
                diff=now - last_seen,
                status="up",
            )
    return False


async def _check_safety_net_timeout(current_time):
    sent_at = state.get("safety_net_sent_at", 0)
    if state.get("safety_net_pending") and (current_time - sent_at) > 180:
        state["safety_net_pending"] = False
        await save_state()


async def _check_outage_detection(current_time, last_seen):
    if (current_time - last_seen) > 180:
        state["status"] = "down"
        state["safety_net_pending"] = False
        down_time_ts = last_seen + get_push_interval()
        state["went_down_at"] = down_time_ts
        await log_event("down", down_time_ts)
        msg = format_event_message(False, down_time_ts, state.get("came_up_at", 0))
        if (
            state.get("quiet_status") == "quiet"
            or state.get("quiet_mode") == "forced_on"
        ):
            state["pending_confirmation"] = True
            _executor.submit(
                send_admin_confirmation,
                down_time_ts,
            )
        else:
            _executor.submit(
                send_telegram,
                msg,
            )
        await save_state()


async def _check_auto_confirmation(current_time):
    if (
        state.get("pending_confirmation")
        and (current_time - state.get("went_down_at", 0)) > 300
    ):
        cfg = get_config()
        quiet_config = cfg.get("advanced", {}).get("quiet_mode", {})
        auto_confirm = quiet_config.get("auto_confirm", True)

        q_mode = state.get("quiet_mode", "auto")

        if q_mode == "forced_on":
            logger.info(
                "Safety Net timeout: Quiet Mode is FORCED ON. Bypassing public alarm."
            )
            state["pending_confirmation"] = False
            await save_state()
            return

        if q_mode == "auto" and state.get("quiet_status") == "quiet":
            logger.info(
                "Safety Net timeout: AUTO Quiet Mode is active. Bypassing public alarm to maintain silence."
            )
            state["pending_confirmation"] = False
            await save_state()
            return

        if not auto_confirm:
            logger.info(
                "Safety Net timeout: auto_confirm is Disabled. Bypassing public alarm."
            )
            state["pending_confirmation"] = False
            await save_state()
            return

        logger.info(
            "Safety Net timeout: Admin did not respond in 5 mins. Assuming real outage. Sending public alarm."
        )
        state["pending_confirmation"] = False
        state["quiet_status"] = "active"

        down_time = state.get("went_down_at", 0)
        msg = format_event_message(False, down_time, state.get("came_up_at", 0))
        _executor.submit(
            send_telegram,
            msg,
        )

        await save_state()


# --- Background Loop Runner with Exponential Backoff ---
_loop_shutdown_event = asyncio.Event()
_loop_shutdown_event.set()


async def request_shutdown():
    _loop_shutdown_event.clear()
    logger.info("loop_shutdown_requested")
    await asyncio.sleep(0.1)


def is_loop_running() -> bool:
    return _loop_shutdown_event.is_set()


async def run_loop_with_backoff(loop_name: str, coro_func, interval: float = 5.0):
    retry_count = 0
    max_backoff = 300
    logger.info("loop_started", loop_name=loop_name)

    while _loop_shutdown_event.is_set():
        try:
            loop_health.labels(loop_name=loop_name).set(1)
            await coro_func()
            retry_count = 0
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            logger.info("loop_cancelled", loop_name=loop_name)
            break
        except Exception as e:
            retry_count += 1
            backoff = min(max_backoff, (2**retry_count) * 5)
            loop_restarts_total.labels(loop_name=loop_name).inc()
            loop_health.labels(loop_name=loop_name).set(0)
            logger.error(
                "loop_error",
                loop_name=loop_name,
                error=str(e),
                retry_count=retry_count,
                backoff=backoff,
            )
            await asyncio.sleep(backoff)

    loop_health.labels(loop_name=loop_name).set(0)
    logger.info("loop_stopped", loop_name=loop_name)


async def _monitor_loop_iteration():
    global _startup_reconciled
    if not _startup_reconciled:
        await reconcile_startup_state()
    await load_state()
    update_worker_heartbeat()
    async with state_mgr:
        current_time = get_current_time()
        last_seen = state["last_seen"]

        if state.get("muted_until", 0) > current_time:
            return

        if state["status"] == "up":
            await _check_safety_net_trigger(current_time, last_seen)
            await _check_safety_net_timeout(current_time)
            await _check_outage_detection(current_time, last_seen)

        await _check_auto_confirmation(current_time)


async def monitor_loop():
    await run_loop_with_backoff("monitor", _monitor_loop_iteration, interval=5.0)


async def _alerts_loop_iteration():
    current_alert = await asyncio.to_thread(get_air_raid_alert)
    new_type = current_alert.get("type", "unknown")
    if new_type == "unknown":
        return
    new_types = {
        alert_type
        for alert_type in current_alert.get("types", [])
        if alert_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED)
    }
    if new_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED):
        new_types.add(new_type)

    await load_state()
    has_transition = False
    pending_message = None
    pending_metric_status = None
    async with state_mgr:
        latest_state = await StorageUtils.load_json_async(STATE_FILE, default={})
        if isinstance(latest_state, dict):
            state.update(latest_state)
        state_snapshot = dict(state)
        stored_types = state.get("alert_types", [])
        if isinstance(stored_types, str):
            stored_types = [stored_types]
        old_types = {
            alert_type
            for alert_type in stored_types
            if alert_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED)
        }
        if not old_types:
            legacy_type = state.get("alert_type")
            if legacy_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED):
                old_types.add(legacy_type)
            elif state.get("alert_status") in ("active", "region"):
                old_types.add(ALERT_TYPE_RED)
            elif state.get("alert_status") == "warning":
                old_types.add(ALERT_TYPE_YELLOW)

        # Stored alert state belongs to one location. If the configured city
        # changed, the previous city's open levels must not be inherited by the
        # new one: close them silently in history and start from a clean state.
        location_key = current_alert.get("location_key") or DEFAULT_ALERT_LOCATION
        is_disabled = new_type == "disabled" or location_key == DISABLED_ALERT_LOCATION
        stored_location = (
            latest_state.get("alert_location")
            if isinstance(latest_state, dict)
            else None
        ) or DEFAULT_ALERT_LOCATION
        if not isinstance(latest_state, dict) or not latest_state:
            stored_location = state.get("alert_location") or DEFAULT_ALERT_LOCATION
        location_changed = stored_location != location_key
        location_history_closed = False
        recovered_new_location_types = set()

        if is_disabled:
            if (
                not location_changed
                and state.get("alert_type") == "disabled"
                and state.get("alert_status") == "disabled"
                and not state.get("alert_types")
            ):
                return
            switch_dt = datetime.datetime.now(KYIV_TZ)
            switch_log = await StorageUtils.load_json_async(
                os.path.join(DATA_DIR, "air_raid_log.json"), default=[]
            )
            if not isinstance(switch_log, list):
                switch_log = []
            open_entries = _open_alert_entries_in_history(switch_log)
            if open_entries:
                logger.info(
                    "air_raid_location_changed",
                    old_location=stored_location,
                    new_location=DISABLED_ALERT_LOCATION,
                    closed_types=sorted(open_entries.keys()),
                )
                for alert_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED):
                    if alert_type in open_entries:
                        switch_log.append(
                            {
                                "timestamp": switch_dt.timestamp(),
                                "event": "clear",
                                "alert_type": alert_type,
                                "date_str": switch_dt.strftime("%Y-%m-%d %H:%M:%S"),
                                "reason": "location_change",
                                "location": open_entries[alert_type].get("location")
                                or stored_location,
                            }
                        )
                if not await StorageUtils.save_json_async(
                    os.path.join(DATA_DIR, "air_raid_log.json"), switch_log[-1000:]
                ):
                    logger.error("air_raid_history_save_failed")
                    return
                location_history_closed = True
            state["alert_start_times"] = {}
            state["alert_start_time"] = None
            state["alert_status"] = "disabled"
            state["alert_type"] = "disabled"
            state["alert_types"] = []
            state["alert_city"] = False
            state["alert_region"] = False
            state["alert_location"] = DISABLED_ALERT_LOCATION
            if not await save_state():
                logger.error("air_raid_state_save_failed")
                state.clear()
                state.update(state_snapshot)
                return
            has_transition = location_history_closed
            if has_transition:
                trigger_daily_report_update()
                trigger_weekly_report_update()
            return

        if location_changed:
            # Reconcile history independently of the stored levels: state and
            # history can disagree (e.g. a failed state save after a previous
            # switch already recorded the new city's active alert).
            switch_dt = datetime.datetime.now(KYIV_TZ)
            switch_log = await StorageUtils.load_json_async(
                os.path.join(DATA_DIR, "air_raid_log.json"), default=[]
            )
            if not isinstance(switch_log, list):
                switch_log = []
            open_entries = _open_alert_entries_in_history(switch_log)
            stale_open_types = {
                alert_type
                for alert_type, meta in open_entries.items()
                if meta.get("location") != location_key
            }
            already_open_for_new = {
                alert_type: meta
                for alert_type, meta in open_entries.items()
                if meta.get("location") == location_key
            }
            logger.info(
                "air_raid_location_changed",
                old_location=stored_location,
                new_location=location_key,
                closed_types=sorted(stale_open_types),
                preserved_types=sorted(already_open_for_new.keys()),
            )
            for alert_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED):
                if alert_type in stale_open_types:
                    switch_log.append(
                        {
                            "timestamp": switch_dt.timestamp(),
                            "event": "clear",
                            "alert_type": alert_type,
                            "date_str": switch_dt.strftime("%Y-%m-%d %H:%M:%S"),
                            "reason": "location_change",
                            "location": open_entries[alert_type].get("location")
                            or stored_location,
                        }
                    )
            if stale_open_types:
                if not await StorageUtils.save_json_async(
                    os.path.join(DATA_DIR, "air_raid_log.json"), switch_log[-1000:]
                ):
                    logger.error("air_raid_history_save_failed")
                    return
                location_history_closed = True
            old_types = set(already_open_for_new.keys())
            recovered_new_location_types = set(already_open_for_new.keys())
            state["alert_start_times"] = {
                alert_type: meta["timestamp"]
                for alert_type, meta in already_open_for_new.items()
            }
            state["alert_start_time"] = state["alert_start_times"].get(
                ALERT_TYPE_RED
            ) or state["alert_start_times"].get(ALERT_TYPE_YELLOW)

        old_type = (
            ALERT_TYPE_RED
            if ALERT_TYPE_RED in old_types
            else ALERT_TYPE_YELLOW
            if ALERT_TYPE_YELLOW in old_types
            else "clear"
        )
        changed_types = old_types.symmetric_difference(new_types)
        log_data = []
        history_sync_types = set()
        if changed_types or new_types:
            log_data = await StorageUtils.load_json_async(
                os.path.join(DATA_DIR, "air_raid_log.json"), default=[]
            )
            if not isinstance(log_data, list):
                log_data = []
            history_sync_types = _typed_alert_history_sync_types(
                new_types, _last_typed_alert_events(log_data)
            )
        if (
            not changed_types
            and not history_sync_types
            and old_type == new_type
            and not location_changed
        ):
            return
        has_transition = bool(
            changed_types or history_sync_types or location_history_closed
        )

        now_dt = datetime.datetime.now(KYIV_TZ)
        time_str = now_dt.strftime("%H:%M")

        cfg = get_config()
        can_notify = (
            cfg.get("advanced", {})
            .get("notifications", {})
            .get("telegram_air_raid_alerts", True)
        )
        if str(can_notify).lower() in ("false", "0", "no"):
            can_notify = False
        else:
            can_notify = bool(can_notify)

        # Quiet Mode check: strictly suppress all air raid Telegram alerts during quiet mode
        is_quiet = (
            state.get("quiet_status") == "quiet"
            or state.get("quiet_mode") == "forced_on"
        )
        if is_quiet:
            can_notify = False
            logger.info(
                "Quiet mode active (quiet_status=%s, quiet_mode=%s): Suppressing air raid Telegram alert.",
                state.get("quiet_status"),
                state.get("quiet_mode"),
            )

        if changed_types or history_sync_types:
            for alert_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED):
                if alert_type not in (changed_types | history_sync_types):
                    continue
                event_type = "active" if alert_type in new_types else "clear"
                log_data.append(
                    {
                        "timestamp": now_dt.timestamp(),
                        "event": event_type,
                        "alert_type": alert_type,
                        "date_str": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "location": location_key,
                    }
                )
            if not await StorageUtils.save_json_async(
                os.path.join(DATA_DIR, "air_raid_log.json"), log_data[-1000:]
            ):
                logger.error("air_raid_history_save_failed")
                return

        # Maintain per-level alert start times
        if "alert_start_times" not in state or not isinstance(
            state.get("alert_start_times"), dict
        ):
            state["alert_start_times"] = {}
        alert_start_times = state["alert_start_times"]

        now_ts = now_dt.timestamp()
        started_types = new_types.difference(old_types)
        cleared_types = old_types.difference(new_types)

        # Set start times for newly active levels
        for alert_type in (ALERT_TYPE_YELLOW, ALERT_TYPE_RED):
            if alert_type in new_types:
                if alert_type in started_types:
                    alert_start_times[alert_type] = now_ts
                elif alert_type not in alert_start_times:
                    rec_ts = _get_or_recover_alert_start_time(
                        alert_type, state, log_data
                    )
                    if rec_ts is not None:
                        alert_start_times[alert_type] = rec_ts

        # Calculate duration and clear start times for cleared levels
        cleared_durations = {}
        for alert_type in cleared_types:
            start_ts = alert_start_times.get(alert_type)
            if not start_ts:
                start_ts = _get_or_recover_alert_start_time(alert_type, state, log_data)
            if (
                start_ts
                and isinstance(start_ts, (int, float))
                and 0 <= (now_ts - start_ts) <= 24 * 3600
            ):
                cleared_durations[alert_type] = int(now_ts - start_ts)
            else:
                cleared_durations[alert_type] = None
            alert_start_times.pop(alert_type, None)

        if can_notify:
            if cleared_types and new_types:
                # Transition where some level(s) cleared while others remain or started
                if (
                    ALERT_TYPE_RED in cleared_types
                    and ALERT_TYPE_YELLOW in new_types
                    and ALERT_TYPE_RED not in new_types
                ):
                    # Red cleared, Yellow remains
                    dur_sec = cleared_durations.get(ALERT_TYPE_RED)
                    duration_str = ""
                    if dur_sec is not None:
                        hours, mins = dur_sec // 3600, (dur_sec % 3600) // 60
                        duration_str = (
                            f"\nяка тривала {hours} год {mins} хв"
                            if hours > 0
                            else f"\nяка тривала {mins} хв"
                        )
                    pending_message = (
                        f"{ALERT_CLEAR_ICON} <b>{time_str} ВІДБІЙ ТРИВОГИ (червоний рівень)</b>{duration_str}\n"
                        f"{ALERT_WARNING_ICON} Залишається жовтий рівень попередження"
                    )
                    pending_metric_status = "clear_red"
                elif (
                    ALERT_TYPE_YELLOW in cleared_types
                    and ALERT_TYPE_RED in new_types
                    and ALERT_TYPE_YELLOW not in new_types
                ):
                    # Yellow cleared, Red remains
                    dur_sec = cleared_durations.get(ALERT_TYPE_YELLOW)
                    duration_str = ""
                    if dur_sec is not None:
                        hours, mins = dur_sec // 3600, (dur_sec % 3600) // 60
                        duration_str = (
                            f"\nяка тривала {hours} год {mins} хв"
                            if hours > 0
                            else f"\nяка тривала {mins} хв"
                        )
                    pending_message = (
                        f"{ALERT_CLEAR_ICON} <b>{time_str} ВІДБІЙ ПОПЕРЕДЖЕННЯ (жовтий рівень)</b>{duration_str}\n"
                        f"{ALERT_CRITICAL_ICON} Залишається червоний рівень небезпеки"
                    )
                    pending_metric_status = "clear_yellow"
                elif started_types:
                    top_new = (
                        ALERT_TYPE_RED
                        if ALERT_TYPE_RED in started_types
                        else ALERT_TYPE_YELLOW
                    )
                    pending_message = format_air_raid_start_message(
                        top_new,
                        time_str,
                        current_alert.get("location")
                        or current_alert.get("area", "м. Київ"),
                    )
                    cleared_label = format_level_names(cleared_types)
                    if cleared_label:
                        pending_message += f"\n↘️ Відбій: {cleared_label}"
                    pending_metric_status = top_new
            elif cleared_types and not new_types:
                # ALL levels cleared
                if len(cleared_types) == 1:
                    lvl = list(cleared_types)[0]
                    dur_sec = cleared_durations.get(lvl)
                    duration_str = ""
                    if dur_sec is not None:
                        hours, mins = dur_sec // 3600, (dur_sec % 3600) // 60
                        duration_str = (
                            f"\nяка тривала {hours} год {mins} хв"
                            if hours > 0
                            else f"\nяка тривала {mins} хв"
                        )
                    pending_message = format_air_raid_clear_message(
                        old_types, time_str, duration_str
                    )
                else:
                    # Multiple levels clearing simultaneously: format independent durations
                    dur_parts = []
                    for lvl, lbl in [
                        (ALERT_TYPE_YELLOW, "жовтий рівень"),
                        (ALERT_TYPE_RED, "червоний рівень"),
                    ]:
                        if lvl in cleared_types:
                            d_sec = cleared_durations.get(lvl)
                            if d_sec is not None:
                                h, m = d_sec // 3600, (d_sec % 3600) // 60
                                dur_text = f"{h} год {m} хв" if h > 0 else f"{m} хв"
                                dur_parts.append(f"• {lbl} — тривала {dur_text}")
                            else:
                                dur_parts.append(f"• {lbl} — тривалість невідома")
                    dur_block = ("\n" + "\n".join(dur_parts)) if dur_parts else ""
                    pending_message = f"{ALERT_CLEAR_ICON} <b>{time_str} ВІДБІЙ ТРИВОГИ</b>\n(відбій для всіх рівнів){dur_block}"
                pending_metric_status = "clear"
            elif started_types and not cleared_types:
                # Level(s) started
                top_started = (
                    ALERT_TYPE_RED
                    if ALERT_TYPE_RED in started_types
                    else ALERT_TYPE_YELLOW
                )
                pending_message = format_air_raid_start_message(
                    top_started,
                    time_str,
                    current_alert.get("location")
                    or current_alert.get("area", "м. Київ"),
                )
                pending_metric_status = top_started
            elif not cleared_types and (recovered_new_location_types & new_types):
                recovered_active = recovered_new_location_types & new_types
                top_recovered = (
                    ALERT_TYPE_RED
                    if ALERT_TYPE_RED in recovered_active
                    else ALERT_TYPE_YELLOW
                )
                pending_message = format_air_raid_start_message(
                    top_recovered,
                    time_str,
                    current_alert.get("location")
                    or current_alert.get("area", "м. Київ"),
                )
                pending_metric_status = top_recovered

        # Backward-compatible sync for legacy alert_start_time
        if ALERT_TYPE_RED in new_types:
            state["alert_start_time"] = alert_start_times.get(ALERT_TYPE_RED)
        elif ALERT_TYPE_YELLOW in new_types:
            state["alert_start_time"] = alert_start_times.get(ALERT_TYPE_YELLOW)
        else:
            state["alert_start_time"] = None

        state["alert_status"] = (
            "active"
            if new_type == ALERT_TYPE_RED
            else "warning"
            if new_type == ALERT_TYPE_YELLOW
            else "clear"
        )
        state["alert_type"] = new_type
        state["alert_types"] = sorted(new_types)
        state["alert_city"] = bool(current_alert.get("city"))
        state["alert_region"] = bool(current_alert.get("region"))
        state["alert_location"] = location_key
        if not await save_state():
            logger.error("air_raid_state_save_failed")
            state.clear()
            state.update(state_snapshot)
            return

    if pending_message:
        _executor.submit(send_telegram, pending_message)
    if pending_metric_status:
        air_raid_alerts_total.labels(status=pending_metric_status).inc()

    if has_transition:
        trigger_daily_report_update()
        trigger_weekly_report_update()


async def alerts_loop():
    await run_loop_with_backoff("alerts", _alerts_loop_iteration, interval=60.0)


async def sync_schedules():
    """
    Syncs schedules from API or local parsing.
    Returns True if the schedule data has actually changed.
    """
    sync_success = False
    has_changed = False

    # Helper to get file hash
    def get_file_hash(filepath):
        if not os.path.exists(filepath):
            return None
        with open(filepath, "rb") as f:
            return hashlib.md5(f.read(), usedforsecurity=False).hexdigest()

    if SCHEDULE_API_URL:
        try:
            logger.info(f"Syncing schedules from {SCHEDULE_API_URL}...")
            urls = {
                SCHEDULE_FILE: f"{SCHEDULE_API_URL}/last_schedules.json",
                HISTORY_FILE: f"{SCHEDULE_API_URL}/schedule_history.json",
            }

            old_hashes = {f: get_file_hash(f) for f in urls.keys()}

            for local_file, url in urls.items():
                r = requests.get(url, timeout=10)
                if r.status_code == 200:
                    temp_path = f"{local_file}.tmp"
                    with open(temp_path, "wb") as f:
                        f.write(r.content)
                    os.replace(temp_path, local_file)

            new_hashes = {f: get_file_hash(f) for f in urls.keys()}
            if old_hashes[SCHEDULE_FILE] != new_hashes[SCHEDULE_FILE]:
                has_changed = True
                logger.info("API Sync: Schedule changed.")

            sync_success = True
        except Exception as e:
            logger.error(f"Failed to sync schedules via API: {e}")

    if not sync_success:
        logger.info("Starting local schedule parsing...")
        start_time = time.time()
        config_path = os.path.join(DATA_DIR, "config.json")
        result = await update_local_schedules(config_path, SCHEDULE_FILE)

        try:
            from app.metrics import schedule_parsing_duration

            schedule_parsing_duration.observe(time.time() - start_time)
        except ImportError:
            pass

        if isinstance(result, tuple) and len(result) == 2:
            sync_success = bool(result[0])
            has_changed = bool(result[1])
        else:
            sync_success = False
            has_changed = False
        if has_changed:
            logger.info("Local Parsing: Schedule changed.")

    if sync_success:
        schedule_syncs_total.labels(status="success").inc()
    else:
        schedule_syncs_total.labels(status="failed").inc()

    if has_changed:
        # Trigger updates since data changed
        trigger_daily_report_update()
        trigger_weekly_report_update()

        # Check for specific outage slots to trigger immediate text alerts if needed
        try:
            if os.path.exists(SCHEDULE_FILE):
                with open(SCHEDULE_FILE, "r") as f:
                    data = json.load(f)
                should_alert = False
                for s_key in ["github", "yasno"]:
                    sources = data.get(s_key, {})
                    for group_name, days in sources.items():
                        for d, day_data in days.items():
                            if day_data.get("slots") and any(
                                s is False for s in day_data["slots"]
                            ):
                                should_alert = True
                                break
                        if should_alert:
                            break
                    if should_alert:
                        break

                if should_alert:
                    # Double check hash to avoid duplicate text alerts
                    slots_structure = {
                        s_key: {
                            gn: {
                                d: day_data["slots"]
                                for d, day_data in days.items()
                                if day_data.get("slots")
                                and any(s is False for s in day_data["slots"])
                            }
                            for gn, days in data.get(s_key, {}).items()
                        }
                        for s_key in ["github", "yasno"]
                    }
                    current_hash = hashlib.md5(
                        json.dumps(slots_structure, sort_keys=True).encode(),
                        usedforsecurity=False,
                    ).hexdigest()

                    async with state_mgr:
                        if current_hash != state.get("last_schedule_hash"):
                            state["last_schedule_hash"] = current_hash
                            state["quiet_status"] = (
                                "active"  # Disable quiet mode if schedule appears
                            )
                            await save_state()
                            logger.info(
                                "Triggering text report alert due to schedule change..."
                            )
                            trigger_text_report_update()
        except Exception as e:
            logger.error(f"Error in schedule change alert logic: {e}")

    return has_changed


def check_quiet_mode_eligibility():
    now = time.time()
    cutoff_24h_ago = now - (24 * 3600)
    try:
        if os.path.exists(EVENT_LOG_FILE):
            with open(EVENT_LOG_FILE, "r") as f:
                logs = json.load(f)
                if any(
                    entry.get("event") == "down"
                    and entry.get("timestamp", 0) >= cutoff_24h_ago
                    for entry in logs
                ):
                    return False
    except Exception:
        return False
    try:
        if os.path.exists(SCHEDULE_FILE):
            with open(SCHEDULE_FILE, "r") as f:
                data = json.load(f)
            now_dt = datetime.datetime.fromtimestamp(now, KYIV_TZ)
            today_str, tomorrow_str = (
                now_dt.strftime("%Y-%m-%d"),
                (now_dt + datetime.timedelta(days=1)).strftime("%Y-%m-%d"),
            )
            current_slot_idx = (now_dt.hour * 2) + (1 if now_dt.minute >= 30 else 0)
            for s_key in ["github", "yasno"]:
                for gn, days in data.get(s_key, {}).items():
                    all_slots = (
                        days.get(today_str, {}).get("slots") or ([True] * 48)
                    ) + (days.get(tomorrow_str, {}).get("slots") or ([True] * 48))
                    if any(
                        all_slots[i] is False
                        for i in range(
                            current_slot_idx, min(current_slot_idx + 48, len(all_slots))
                        )
                    ):
                        return False
        else:
            return False
    except Exception:
        return False
    return True


async def schedule_loop():
    weekly_sent_date = None
    last_weekly_attempt_ts = 0.0
    last_prune_date = None

    async def _schedule_iteration():
        nonlocal weekly_sent_date, last_weekly_attempt_ts, last_prune_date

        now = datetime.datetime.now(KYIV_TZ)
        now_str = now.strftime("%H:%M")
        today_date = now.strftime("%Y-%m-%d")
        yesterday_date = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d")

        # Daily Final Retry Window: 00:01 - 00:10 Europe/Kyiv
        if now.hour == 0 and 1 <= now.minute <= 10:
            if not is_daily_final_delivered(yesterday_date):
                trigger_daily_report_update(is_final=True, date_str=yesterday_date)
            if last_prune_date != today_date:
                prune_old_data()
                create_backup("daily_auto")
                last_prune_date = today_date

        cfg = get_config()
        report_times = (
            cfg.get("advanced", {}).get("notifications", {}).get("report_times", [])
        )
        if now_str in report_times:
            logger.info(f"Triggering scheduled report at {now_str}...")
            trigger_daily_report_update(is_final=False)

        await check_schedule_reminders()

        if now.minute % 10 == 0:
            await sync_schedules()
            trigger_daily_report_update()
            trigger_weekly_report_update()
            trigger_text_report_update()
            await update_quiet_status()

        # Weekly Report Retry Window: Monday 00:15 - 00:25 Europe/Kyiv
        if (
            now.weekday() == 0
            and now.hour == 0
            and 15 <= now.minute <= 25
            and weekly_sent_date != today_date
        ):
            completed_week_target = (now - datetime.timedelta(days=1)).strftime(
                "%Y-%m-%d"
            )
            now_ts = time.time()
            if not is_weekly_delivered(completed_week_target) and (
                now_ts - last_weekly_attempt_ts >= 180.0
            ):
                last_weekly_attempt_ts = now_ts
                try:
                    base_dir = os.path.dirname(os.path.abspath(__file__))
                    subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "app.generate_weekly_report",
                            "--date",
                            completed_week_target,
                        ],
                        check=True,
                        cwd=os.path.dirname(base_dir),
                    )
                    weekly_sent_date = today_date
                except subprocess.CalledProcessError as e:
                    logger.error(
                        "Weekly report delivery failed with non-zero exit code",
                        error=str(e),
                        returncode=e.returncode,
                    )
                    report_generation_errors.labels(report_type="weekly").inc()
                except Exception as e:
                    logger.error(
                        "Weekly report process invocation failed", error=str(e)
                    )
                    report_generation_errors.labels(report_type="weekly").inc()

    await run_loop_with_backoff("schedule", _schedule_iteration, interval=60.0)


async def collect_metrics_job():
    try:
        config_path = os.path.join(DATA_DIR, "config.json")
        if not os.path.exists(config_path):
            config_path = "config.json"
        if not os.path.exists(config_path):
            return

        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)

        aq_cfg = cfg.get("sources", {}).get("air_quality", {})
        if not aq_cfg:
            return

        lat = aq_cfg.get("lat", "50.45")
        lon = aq_cfg.get("lon", "30.52")
        seb_id = aq_cfg.get("seb_station", "17095")

        seb_url = f"https://www.saveecobot.com/station/{seb_id}.json"
        om_url = f"https://air-quality-api.open-meteo.com/v1/air-quality?latitude={lat}&longitude={lon}&current=pm10,pm2_5,us_aqi&timezone=Europe%2FKyiv"
        w_url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m&timezone=Europe%2FKyiv"

        def fetch():
            seb_data = {}
            try:
                r = requests.get(
                    seb_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10
                )
                if r.status_code == 200:
                    seb_data = r.json()
            except Exception:
                pass

            om_data = {}
            try:
                r = requests.get(om_url, timeout=10)
                if r.status_code == 200:
                    om_data = r.json()
            except Exception:
                pass

            w_data = {}
            try:
                r = requests.get(w_url, timeout=10)
                if r.status_code == 200:
                    w_data = r.json()
            except Exception:
                pass

            return seb_data, om_data, w_data

        seb_data, om_data, w_data = await asyncio.to_thread(fetch)

        pm25 = None
        pm10 = None
        seb_temp = None
        seb_hum = None

        if seb_data and "last_data" in seb_data:
            for item in seb_data["last_data"]:
                phen = item.get("phenomenon")
                val = item.get("value")
                if phen == "pm25":
                    pm25 = val
                elif phen == "pm10":
                    pm10 = val
                elif phen == "temperature":
                    seb_temp = val
                elif phen == "humidity":
                    seb_hum = val

        if pm25 is None and om_data:
            pm25 = om_data.get("current", {}).get("pm2_5")
        if pm10 is None and om_data:
            pm10 = om_data.get("current", {}).get("pm10")

        aqi = seb_data.get("aqi")
        if aqi is None:
            if om_data and om_data.get("current", {}).get("us_aqi") is not None:
                aqi = int(om_data["current"]["us_aqi"])
            elif pm25 is not None:
                aqi = int(pm25 * 3)
            else:
                aqi = 0
        else:
            aqi = int(aqi)

        temp = (
            seb_temp
            if seb_temp is not None
            else (w_data.get("current", {}).get("temperature_2m") if w_data else None)
        )
        hum = (
            seb_hum
            if seb_hum is not None
            else (
                w_data.get("current", {}).get("relative_humidity_2m")
                if w_data
                else None
            )
        )

        if temp is not None:
            temp = float(temp)
        if hum is not None:
            hum = float(hum)

        wind_speed = w_data.get("current", {}).get("wind_speed_10m") if w_data else None
        wind_direction = (
            w_data.get("current", {}).get("wind_direction_10m") if w_data else None
        )

        entry = {
            "timestamp": int(time.time()),
            "aqi": aqi,
            "temp": temp,
            "hum": hum,
            "pm25": pm25,
            "pm10": pm10,
            "wind_speed": wind_speed,
            "wind_direction": wind_direction,
        }

        history_file = os.path.join(DATA_DIR, "metrics_history.json")
        history = []
        if os.path.exists(history_file):
            try:
                with open(history_file, "r") as f:
                    history = json.load(f)
            except Exception:
                pass

        from app.storage import StorageUtils

        history.append(entry)

        cutoff = int(time.time()) - 864000
        history = [h for h in history if h.get("timestamp", 0) > cutoff]

        StorageUtils.save_json_sync(history_file, history)

        logger.info(
            f"Metrics collected at {datetime.datetime.now().strftime('%H:%M:%S')}: AQI={aqi}, Temp={temp}, Hum={hum}"
        )
    except Exception as e:
        logger.error(f"Error in collect_metrics_job: {e}")


async def metrics_collector_loop():
    await collect_metrics_job()
    await run_loop_with_backoff("metrics", collect_metrics_job, interval=300.0)
