import asyncio
import fcntl
import json
import os
import time
from contextlib import contextmanager
from typing import Any

import structlog
from pywebpush import WebPushException, webpush

from app.paths import DATA_DIR
from app.storage import StorageUtils

logger = structlog.get_logger()

# VAPID configuration
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "")
VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "")
VAPID_CLAIMS = {
    "sub": "mailto:" + os.environ.get("VAPID_CONTACT_EMAIL", "contact@weby.guru")
}

# Storage path
SUBSCRIPTIONS_FILE = os.path.join(DATA_DIR, "push_subscriptions.json")
SUBSCRIPTIONS_LOCK_FILE = os.path.join(DATA_DIR, "push_subscriptions.lock")

DEFAULT_PUSH_PREFS = {
    "schedule_reminders": False,
    "reminder_minutes": 15,
    "night_policy": "silent",
}
VALID_NIGHT_POLICIES = ("silent", "off", "always")


@contextmanager
def _subscriptions_lock():
    os.makedirs(os.path.dirname(SUBSCRIPTIONS_LOCK_FILE) or ".", exist_ok=True)
    with open(SUBSCRIPTIONS_LOCK_FILE, "a", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def normalize_push_prefs(raw: Any) -> dict:
    if not isinstance(raw, dict):
        return dict(DEFAULT_PUSH_PREFS)
    raw_rem = raw.get("schedule_reminders")
    schedule_reminders = (
        False
        if raw_rem is None
        else str(raw_rem).strip().lower() not in ("false", "0", "no", "")
    )
    try:
        lead = int(raw.get("reminder_minutes", 15))
    except (TypeError, ValueError):
        lead = 15
    night_policy = str(raw.get("night_policy", "silent")).strip().lower()
    if night_policy not in VALID_NIGHT_POLICIES:
        night_policy = "silent"
    return {
        "schedule_reminders": schedule_reminders,
        "reminder_minutes": max(1, min(lead, 180)),
        "night_policy": night_policy,
    }


def _load_subscriptions():
    if os.path.exists(SUBSCRIPTIONS_FILE):
        try:
            with open(SUBSCRIPTIONS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except (json.JSONDecodeError, IOError):
            return []
    return []


def _save_subscriptions(subs):
    StorageUtils.save_json_sync(SUBSCRIPTIONS_FILE, subs)


def save_subscription(subscription_info: dict, prefs: dict | None = None) -> dict:
    endpoint = subscription_info.get("endpoint", "")
    keys = subscription_info.get("keys") or {}
    clean_entry: dict[str, Any] = {"endpoint": endpoint, "keys": keys}
    if "expirationTime" in subscription_info:
        clean_entry["expirationTime"] = subscription_info.get("expirationTime")

    with _subscriptions_lock():
        subs = _load_subscriptions()
        for existing in subs:
            if existing.get("endpoint") == endpoint:
                existing["keys"] = keys
                if "expirationTime" in clean_entry:
                    existing["expirationTime"] = clean_entry["expirationTime"]
                saved_prefs = (
                    normalize_push_prefs(prefs)
                    if prefs is not None
                    else normalize_push_prefs(existing.get("prefs"))
                )
                existing["prefs"] = saved_prefs
                _save_subscriptions(subs)
                logger.info("push_subscription_updated", total=len(subs))
                return saved_prefs

        saved_prefs = normalize_push_prefs(prefs)
        clean_entry["prefs"] = saved_prefs
        subs.append(clean_entry)
        _save_subscriptions(subs)
        logger.info("push_subscription_added", total=len(subs))
        return saved_prefs


def update_subscription_prefs(endpoint: str, prefs: dict) -> dict | None:
    with _subscriptions_lock():
        subs = _load_subscriptions()
        for existing in subs:
            if existing.get("endpoint") == endpoint:
                saved_prefs = normalize_push_prefs(prefs)
                existing["prefs"] = saved_prefs
                _save_subscriptions(subs)
                logger.info("push_subscription_prefs_updated")
                return saved_prefs
        return None


def remove_subscriptions(endpoints: set[str]) -> int:
    if not endpoints:
        return 0
    with _subscriptions_lock():
        subs = _load_subscriptions()
        new_subs = [s for s in subs if s.get("endpoint") not in endpoints]
        removed = len(subs) - len(new_subs)
        if removed:
            _save_subscriptions(new_subs)
            logger.info(
                "push_subscriptions_removed", removed=removed, total=len(new_subs)
            )
        return removed


def remove_subscription(endpoint: str) -> bool:
    return remove_subscriptions({endpoint}) > 0


def get_subscriptions():
    return _load_subscriptions()


def send_push_to_subscription(
    sub: dict,
    title: str,
    body: str,
    url: str = "/",
    silent: bool = False,
    tag: str = "power-status",
    vibrate: list[int] | None = None,
) -> tuple[bool, bool]:
    """Send a single Web Push notification.

    Returns ``(sent_ok, expired)``. Never passes local ``prefs`` metadata to pywebpush.
    """
    if not VAPID_PRIVATE_KEY or not VAPID_PUBLIC_KEY:
        logger.warning(
            "push_vapid_keys_missing",
            msg="Web Push disabled: VAPID keys not configured",
        )
        return False, False

    endpoint = sub.get("endpoint")
    keys = sub.get("keys")
    if not endpoint or not isinstance(keys, dict):
        return False, False

    sub_info: dict[str, Any] = {"endpoint": endpoint, "keys": keys}
    if "expirationTime" in sub:
        sub_info["expirationTime"] = sub.get("expirationTime")

    payload_data: dict[str, Any] = {
        "title": title,
        "body": body,
        "icon": "/static/icon-192.png",
        "badge": "/static/favicon.png",
        "url": url,
        "tag": tag,
        "silent": bool(silent),
        "timestamp": time.time(),
    }
    if vibrate and not silent:
        payload_data["vibrate"] = vibrate

    try:
        webpush(
            subscription_info=sub_info,
            data=json.dumps(payload_data),
            vapid_private_key=VAPID_PRIVATE_KEY,
            vapid_claims=VAPID_CLAIMS,
        )
        return True, False
    except WebPushException as e:
        if e.response and e.response.status_code in (404, 410):
            logger.info("push_subscription_expired", endpoint=endpoint[:50])
            return False, True
        logger.error(
            "push_send_error",
            error=str(e),
            status=getattr(e.response, "status_code", None),
        )
        return False, False
    except Exception as e:
        logger.error("push_send_unexpected_error", error=str(e))
        return False, False


def send_push_notification(title: str, body: str, url: str = "/") -> int:
    if not VAPID_PRIVATE_KEY or not VAPID_PUBLIC_KEY:
        logger.warning(
            "push_vapid_keys_missing",
            msg="Web Push disabled: VAPID keys not configured",
        )
        return 0

    subs = _load_subscriptions()
    if not subs:
        return 0

    sent = 0
    expired: set[str] = set()

    for sub in subs:
        ok, is_expired = send_push_to_subscription(sub, title, body, url=url)
        if ok:
            sent += 1
        elif is_expired and sub.get("endpoint"):
            expired.add(sub["endpoint"])

    if expired:
        remove_subscriptions(expired)

    logger.info(
        "push_notifications_sent",
        sent=sent,
        total=len(subs) - len(expired),
        expired=len(expired),
    )
    return sent


async def send_push_notification_async(title: str, body: str, url: str = "/") -> int:
    return await asyncio.to_thread(send_push_notification, title, body, url)
