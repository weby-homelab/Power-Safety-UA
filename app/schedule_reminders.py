"""Telegram reminders shortly before scheduled outages and power returns.

Runs in its own worker loop (:func:`schedule_reminders_loop`, every 30 s) so
Telegram delays never block ``schedule_loop``. Reminders are opt-in
(``advanced.notifications.telegram_schedule_reminders``), sent silently during
night hours (21:00–07:00 Europe/Kyiv) by default, and deleted from the channel
once the announced event has happened.
"""

import asyncio
import datetime
import json
import math
import os
import time

import structlog

import app.light_service as ls
from app.metrics import (
    state_save_errors,
    telegram_errors_total,
    telegram_messages_total,
)
from app.telegram_client import TelegramClient

logger = structlog.get_logger(__name__)


def _slot_value(value):
    """Schedule slot as bool, or None when the slot is unknown."""
    return value if isinstance(value, bool) else None


def _load_schedule_timeline(now_dt):
    """
    Returns (day_start_dt, slots): 96 half-hour slots for today and tomorrow
    (True = light on, False = scheduled outage, None = unknown), or None when
    today's schedule is missing or emergency (scheduled times are not valid then).
    """
    if not os.path.exists(ls.SCHEDULE_FILE):
        return None
    with open(ls.SCHEDULE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    today_str = now_dt.strftime("%Y-%m-%d")
    tomorrow_str = (now_dt + datetime.timedelta(days=1)).strftime("%Y-%m-%d")

    source, is_emergency = ls.get_best_source_internal(data, today_str)
    if not source or is_emergency:
        return None
    group_key = list(source.keys())[0]
    today_slots = (source[group_key].get(today_str) or {}).get("slots")
    if not today_slots:
        return None
    slots = [_slot_value(v) for v in list(today_slots)[:48]]
    slots += [None] * (48 - len(slots))

    t_source, t_emergency = ls.get_best_source_internal(data, tomorrow_str)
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
    now_dt = datetime.datetime.fromtimestamp(now_ts, ls.KYIV_TZ)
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
    total_min = int(round(max(0.0, seconds) / 60))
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
    cfg = ls.get_config()
    txt = cfg.get("ui", {}).get("text", {})
    if transition["is_up"]:
        default_header = "Через {minutes} хв планове увімкнення світла"
        raw_header = txt.get("reminder_up")
        icon = txt.get("reminder_up_icon", "💡")
    else:
        default_header = "Через {minutes} хв планове відключення"
        raw_header = txt.get("reminder_down")
        icon = txt.get("reminder_down_icon", "🔦")

    header = default_header if raw_header is None else str(raw_header)
    rendered_header = header.replace("{minutes}", str(minutes_left))

    start_dt = transition["start"]
    end_dt = transition.get("end")
    start_t = start_dt.strftime("%H:%M")
    if end_dt is not None:
        # Timestamps, not wall clock: stays correct across a DST switch.
        dur = format_block_duration(end_dt.timestamp() - start_dt.timestamp())
        interval = f"{icon} {start_t} — {end_dt.strftime('%H:%M')} ({dur})"
    else:
        interval = f"{icon} з {start_t}"
    return f"{rendered_header}\n{interval}"


def is_night_quiet_hours(now_ts):
    """True during 21:00–07:00 in KYIV_TZ (silent delivery window)."""
    hour = datetime.datetime.fromtimestamp(now_ts, ls.KYIV_TZ).hour
    return hour >= NIGHT_QUIET_START_HOUR or hour < NIGHT_QUIET_END_HOUR


def get_schedule_reminder_settings():
    notif = ls.get_config().get("advanced", {}).get("notifications", {})

    def as_bool(value, default):
        if value is None:
            return default
        return str(value).strip().lower() not in ("false", "0", "no", "")

    enabled = as_bool(notif.get("telegram_schedule_reminders"), False)
    autodelete = as_bool(notif.get("schedule_reminder_autodelete"), True)
    night_silent = as_bool(notif.get("schedule_reminder_night_silent"), True)
    try:
        lead = int(notif.get("schedule_reminder_minutes", 15))
    except (TypeError, ValueError):
        lead = 15
    return enabled, max(1, min(lead, 180)), autodelete, night_silent


def _reminder_chat_id():
    if "PYTEST_CURRENT_TEST" in os.environ:
        return ls.get_admin_chat_id()
    return ls.get_telegram_channel_id_cfg()


# Give up deleting a reminder this long after its scheduled time
# (message already gone, bot lost rights, Telegram outage, ...).
REMINDER_DELETE_GRACE_SEC = 3600
# How often the worker checks for reminders to send or delete.
REMINDER_LOOP_INTERVAL_SEC = 30.0
SENT_KEYS_TTL_SEC = 86400
# Silent delivery window (local time): 21:00–07:00.
NIGHT_QUIET_START_HOUR = 21
NIGHT_QUIET_END_HOUR = 7

# Changes that could not be written to the state file yet. They are re-applied
# on every commit, so a failed save never causes a duplicate reminder or a
# reminder that is never deleted (the monitor loop reloads state from disk).
_unsaved = {"sent": {}, "added": [], "removed": set()}


def _has_unsaved():
    return bool(_unsaved["sent"] or _unsaved["added"] or _unsaved["removed"])


def _apply_unsaved(now_ts):
    sent = ls.state.get("schedule_reminders_sent")
    sent = dict(sent) if isinstance(sent, dict) else {}
    sent.update(_unsaved["sent"])
    ls.state["schedule_reminders_sent"] = {
        k: v for k, v in sent.items() if v >= now_ts - SENT_KEYS_TTL_SEC
    }

    msgs = ls.state.get("schedule_reminder_messages")
    msgs = list(msgs) if isinstance(msgs, list) else []
    known = {m.get("message_id") for m in msgs}
    msgs += [m for m in _unsaved["added"] if m["message_id"] not in known]
    ls.state["schedule_reminder_messages"] = [
        m for m in msgs if m.get("message_id") not in _unsaved["removed"]
    ]


async def _commit(now_ts, sent=None, added=(), removed=()):
    """Merges reminder changes into freshly loaded state and saves it."""
    _unsaved["sent"].update(sent or {})
    _unsaved["added"].extend(added)
    _unsaved["removed"].update(removed)
    if not _has_unsaved():
        return True
    async with ls.state_mgr:
        await ls.load_state()
        _apply_unsaved(now_ts)
        ok = await ls.save_state()
        if not ok:
            ok = await ls.save_state()
    if ok:
        _unsaved["sent"].clear()
        _unsaved["added"].clear()
        _unsaved["removed"].clear()
    else:
        state_save_errors.inc()
        logger.error("schedule_reminder_state_save_failed")
    return bool(ok)


async def cleanup_schedule_reminders(now_ts):
    """Deletes reminders whose scheduled event has happened (or the light already switched)."""
    pending = ls.state.get("schedule_reminder_messages")
    if not isinstance(pending, list) or not pending:
        return 0
    pending = list(pending)
    token = ls.get_telegram_token()
    removed = []
    for item in pending:
        try:
            at = float(item.get("at", 0))
            target = "up" if item.get("is_up") else "down"
            if now_ts < at and ls.state.get("status") != target:
                continue
            ok = False
            permanent = False
            if token and item.get("chat_id") and item.get("message_id"):
                client = TelegramClient(token, item["chat_id"])
                ok = await asyncio.to_thread(client.delete_message, item["message_id"])
                permanent = getattr(client, "last_delete_permanent", False) is True
            if ok or permanent or now_ts >= at + REMINDER_DELETE_GRACE_SEC:
                removed.append(item.get("message_id"))
        except Exception as e:
            logger.error(f"Schedule reminder cleanup error: {e}")
    if removed:
        await _commit(now_ts, removed=removed)
    return len(removed)


async def check_schedule_reminders(now_ts=None):
    """Telegram reminder N minutes before each scheduled outage and power return.

    ``now_ts`` pins the clock (tests); by default the live time is re-read
    before each step, because Telegram calls can take a while.
    """
    live = now_ts is None

    def clock():
        return time.time() if live else now_ts

    if _has_unsaved():
        await _commit(clock())

    enabled, lead, autodelete, night_silent = get_schedule_reminder_settings()

    # Runs even when reminders are switched off, so nothing is left behind.
    await cleanup_schedule_reminders(clock())

    if not enabled:
        return []
    if (
        ls.state.get("quiet_mode") == "forced_on"
        or ls.state.get("quiet_status") == "quiet"
    ):
        return []

    try:
        transitions = get_upcoming_schedule_transitions(clock(), lead * 60)
    except Exception as e:
        logger.error(f"Schedule reminder error: {e}")
        return []

    sent = ls.state.get("schedule_reminders_sent")
    sent = sent if isinstance(sent, dict) else {}
    token, chat_id = ls.get_telegram_token(), _reminder_chat_id()

    messages = []
    for tr in transitions:
        key = f"{tr['start'].strftime('%Y-%m-%dT%H:%M')}|{'up' if tr['is_up'] else 'down'}"
        if key in sent or key in _unsaved["sent"]:
            continue
        # Light is already in the target state: the reminder would be noise.
        if ls.state.get("status") == ("up" if tr["is_up"] else "down"):
            continue
        if not token or not chat_id:
            logger.info("Telegram configuration missing (TOKEN or CHAT_ID)")
            break
        now = clock()
        if tr["at"] <= now:
            continue  # the event started while earlier Telegram calls ran
        minutes_left = max(1, math.ceil((tr["at"] - now) / 60))
        msg = format_schedule_reminder(tr, minutes_left)
        silent = night_silent and is_night_quiet_hours(now)
        client = TelegramClient(token, chat_id)
        message_id = await asyncio.to_thread(client.send_message, msg, silent=silent)
        if not message_id:
            # Not recorded: retried on the next check while still upcoming.
            telegram_errors_total.inc()
            logger.warning("schedule_reminder_send_failed", key=key)
            continue
        telegram_messages_total.labels(type="channel").inc()
        added = []
        if autodelete:
            added.append(
                {
                    "chat_id": str(chat_id),
                    "message_id": message_id,
                    "at": tr["at"],
                    "is_up": tr["is_up"],
                }
            )
        await _commit(clock(), sent={key: tr["at"]}, added=added)
        messages.append(msg)
        logger.info(
            "schedule_reminder_sent",
            key=key,
            minutes_left=minutes_left,
            silent=silent,
        )
    return messages


async def schedule_reminders_loop():
    """Own worker loop, so slow Telegram calls never delay schedule_loop."""
    await ls.run_loop_with_backoff(
        "schedule_reminders",
        check_schedule_reminders,
        interval=REMINDER_LOOP_INTERVAL_SEC,
    )
