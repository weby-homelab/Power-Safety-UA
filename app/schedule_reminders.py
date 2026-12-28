"""Schedule reminders shortly before planned outages and power returns.

Runs in its own worker loop (:func:`schedule_reminders_loop`, every 30 s) so
delivery delays never block ``schedule_loop``.

- Telegram channel reminders are opt-in
  (``advanced.notifications.telegram_schedule_reminders``), sent silently during
  night hours (21:00–07:00 Europe/Kyiv) by default, and deleted from the channel
  once the announced event has happened.
- Personal PWA Web Push reminders are configured per device via ``prefs`` on the
  push subscription and run independently of Telegram channel settings and
  Telegram Quiet Mode (supporting ``silent``, ``off``, and 24/7 ``always``
  night-shift policies).
"""

import asyncio
import datetime
import hashlib
import json
import math
import os
import time

import structlog

import app.light_service as ls
from app.metrics import (
    push_notifications_total,
    state_save_errors,
    telegram_errors_total,
    telegram_messages_total,
)
from app.push_service import (
    get_subscriptions,
    normalize_push_prefs,
    remove_subscriptions,
    send_push_to_subscription,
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


def format_pwa_schedule_reminder(transition, minutes_left):
    """Returns (title, body) tuple for a personal Web Push schedule reminder."""
    if transition["is_up"]:
        title = f"💡 Планове увімкнення через {minutes_left} хв"
        icon = "💡"
    else:
        title = f"⚡ Планове відключення через {minutes_left} хв"
        icon = "🔦"

    start_dt = transition["start"]
    end_dt = transition.get("end")
    start_t = start_dt.strftime("%H:%M")
    if end_dt is not None:
        dur = format_block_duration(end_dt.timestamp() - start_dt.timestamp())
        body = f"{icon} {start_t} — {end_dt.strftime('%H:%M')} ({dur})"
    else:
        body = f"{icon} з {start_t}"
    return title, body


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
_unsaved = {"sent": {}, "added": [], "removed": set(), "pwa_sent": {}}


def _has_unsaved():
    return bool(
        _unsaved["sent"]
        or _unsaved["added"]
        or _unsaved["removed"]
        or _unsaved["pwa_sent"]
    )


def _apply_unsaved(now_ts):
    sent = ls.state.get("schedule_reminders_sent")
    sent = dict(sent) if isinstance(sent, dict) else {}
    sent.update(_unsaved["sent"])
    ls.state["schedule_reminders_sent"] = {
        k: v for k, v in sent.items() if v >= now_ts - SENT_KEYS_TTL_SEC
    }

    pwa_sent = ls.state.get("pwa_schedule_reminders_sent")
    pwa_sent = dict(pwa_sent) if isinstance(pwa_sent, dict) else {}
    pwa_sent.update(_unsaved["pwa_sent"])
    ls.state["pwa_schedule_reminders_sent"] = {
        k: v for k, v in pwa_sent.items() if v >= now_ts - SENT_KEYS_TTL_SEC
    }

    msgs = ls.state.get("schedule_reminder_messages")
    msgs = list(msgs) if isinstance(msgs, list) else []
    known = {m.get("message_id") for m in msgs}
    msgs += [m for m in _unsaved["added"] if m["message_id"] not in known]
    ls.state["schedule_reminder_messages"] = [
        m for m in msgs if m.get("message_id") not in _unsaved["removed"]
    ]


async def _commit(now_ts, sent=None, added=(), removed=(), pwa_sent=None):
    """Merges reminder changes into freshly loaded state and saves it."""
    _unsaved["sent"].update(sent or {})
    _unsaved["added"].extend(added)
    _unsaved["removed"].update(removed)
    _unsaved["pwa_sent"].update(pwa_sent or {})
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
        _unsaved["pwa_sent"].clear()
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


async def check_pwa_schedule_reminders(clock):
    """Personal Web Push schedule reminders decoupled from Telegram settings.

    Each subscriber chooses whether to enable reminders, how many minutes ahead
    to alert (1–180), and how to behave during 21:00–07:00 KYIV_TZ:
    ``silent`` (no sound/vibration), ``off`` (skip at night), or ``always``
    (24/7 night-shift mode with sound and vibration, even if Telegram Quiet
    Mode is active).
    """
    subs = await asyncio.to_thread(get_subscriptions)
    if not isinstance(subs, list) or not subs:
        return 0

    reminder_subs = []
    for sub in subs:
        if not isinstance(sub, dict) or not sub.get("endpoint") or not sub.get("keys"):
            continue
        prefs = normalize_push_prefs(sub.get("prefs"))
        if prefs["schedule_reminders"]:
            reminder_subs.append((sub, prefs))

    if not reminder_subs:
        return 0

    max_lead = max(p["reminder_minutes"] for _, p in reminder_subs)
    try:
        transitions = get_upcoming_schedule_transitions(clock(), max_lead * 60)
    except Exception as e:
        logger.error(f"PWA schedule reminder error: {e}")
        return 0

    if not transitions:
        return 0

    pwa_sent = ls.state.get("pwa_schedule_reminders_sent")
    pwa_sent = pwa_sent if isinstance(pwa_sent, dict) else {}
    new_pwa_sent = {}
    expired_endpoints = set()
    sent_count = 0

    for sub, prefs in reminder_subs:
        endpoint = sub["endpoint"]
        ep_hash = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:12]
        lead_sec = prefs["reminder_minutes"] * 60
        policy = prefs["night_policy"]

        for tr in transitions:
            if ls.state.get("status") == ("up" if tr["is_up"] else "down"):
                continue
            now = clock()
            remaining = tr["at"] - now
            if remaining <= 0 or remaining > lead_sec:
                continue

            tr_key = f"{tr['start'].strftime('%Y-%m-%dT%H:%M')}|{'up' if tr['is_up'] else 'down'}"
            pwa_key = f"{ep_hash}|{tr_key}"
            if (
                pwa_key in pwa_sent
                or pwa_key in _unsaved["pwa_sent"]
                or pwa_key in new_pwa_sent
            ):
                continue

            night = is_night_quiet_hours(now)
            if night and policy == "off":
                continue

            silent = night and policy == "silent"
            vibrate = (
                [250, 100, 250, 100, 250] if (night and policy == "always") else None
            )
            minutes_left = max(1, math.ceil(remaining / 60))
            title, body = format_pwa_schedule_reminder(tr, minutes_left)
            tag = f"schedule-reminder-{tr_key}"

            sent_ok, expired = await asyncio.to_thread(
                send_push_to_subscription,
                sub,
                title,
                body,
                "/",
                silent,
                tag,
                vibrate,
            )
            if expired:
                expired_endpoints.add(endpoint)
                break
            if sent_ok:
                push_notifications_total.inc()
                new_pwa_sent[pwa_key] = tr["at"]
                sent_count += 1
                logger.info(
                    "pwa_schedule_reminder_sent",
                    key=tr_key,
                    sub_hash=ep_hash,
                    minutes_left=minutes_left,
                    silent=silent,
                    night_policy=policy,
                )

    if expired_endpoints:
        await asyncio.to_thread(remove_subscriptions, expired_endpoints)
    if new_pwa_sent:
        await _commit(clock(), pwa_sent=new_pwa_sent)
    return sent_count


async def check_schedule_reminders(now_ts=None):
    """Telegram + personal PWA reminders before scheduled outages and returns.

    ``now_ts`` pins the clock (tests); by default the live time is re-read
    before each step, because Telegram/Push calls can take a while.
    """
    live = now_ts is None

    def clock():
        return time.time() if live else now_ts

    if _has_unsaved():
        await _commit(clock())

    enabled, lead, autodelete, night_silent = get_schedule_reminder_settings()

    # Runs even when reminders are switched off, so nothing is left behind.
    await cleanup_schedule_reminders(clock())

    # Personal PWA reminders are independent of Telegram settings & Quiet Mode.
    await check_pwa_schedule_reminders(clock)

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
