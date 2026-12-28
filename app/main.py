import requests
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import os
import time
import re
import asyncio
import anyio
import cachetools
import httpx
import structlog
from contextlib import asynccontextmanager
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

import secrets
import hashlib

from typing import Optional

from fastapi import (
    FastAPI,
    Request,
    HTTPException,
    BackgroundTasks,
    Header,
    Body,
    Query,
)
from fastapi.responses import JSONResponse, FileResponse, PlainTextResponse, Response
from fastapi.templating import Jinja2Templates
from prometheus_client import make_asgi_app

from sse_starlette.sse import EventSourceResponse
from app.metrics import (
    http_requests_total,
    http_request_duration,
    active_sse_connections,
)

# Запуск ініціалізації для нових користувачів
from scripts import bootstrap

bootstrap.perform_cold_start_if_needed()

from app.paths import DATA_DIR, EVENT_LOG_FILE  # noqa: E402

from app.light_service import (  # noqa: E402
    load_state,
    save_state,
    state,
    state_mgr,
    format_duration,
    log_event,
    get_schedule_context,
    send_telegram,
    get_deviation_info,
    format_event_message,
    get_next_scheduled_event,
    get_air_raid_alert,
    get_push_interval,
    get_advanced_setting,
    update_quiet_status,
    sync_schedules,
    create_backup,
    list_backups,
    restore_backup,
    get_telegram_token,
    get_telegram_channel_id_cfg,
    KYIV_TZ,
    PLAN_ICON,
    POWER_DOWN_ICON,
    POWER_UP_ICON,
)

from app.push_service import (  # noqa: E402
    save_subscription,
    update_subscription_prefs,
    remove_subscription,
    send_push_notification,
    VAPID_PUBLIC_KEY,
)
from app.reports.visual import UNKNOWN_ICON  # noqa: E402
from app.storage import StorageUtils  # noqa: E402
from app.models import (  # noqa: E402
    AdminConfigRequest,
    PushPreferencesUpdateRequest,
    PushSubscribePayload,
    PushUnsubscribeRequest,
    QuietModeRequest,
    SafetyNetReactRequest,
    LogAddRequest,
    RestoreBackupRequest,
)
from app.voltage_service import (  # noqa: E402
    normalize_grid_voltage,
    record_voltage_sample_async,
)


async def _async_telegram_post(url: str, data: dict) -> None:
    try:
        await http_client.post(url, json=data)
    except httpx.HTTPError as e:
        logger.warning("telegram_api_error", url=url, error=str(e))


async def _safe_send_telegram(msg: str) -> None:
    await asyncio.to_thread(send_telegram, msg)


async def _safe_send_push_notification(title: str, body: str, url: str = "/") -> None:
    await asyncio.to_thread(send_push_notification, title, body, url)


# Centralized observability: structured logging + optional OpenTelemetry tracing
from app.observability import (  # noqa: E402
    configure_structlog,
    init_telemetry,
    RequestTracingMiddleware,
)

configure_structlog()
logger = structlog.get_logger()

# Shared httpx client for async Telegram API calls
http_client: httpx.AsyncClient = None  # type: ignore[assignment]


@asynccontextmanager
async def lifespan(app: FastAPI):
    global http_client
    limiter = anyio.to_thread.current_default_thread_limiter()
    limiter.total_tokens = 100
    http_client = httpx.AsyncClient(timeout=httpx.Timeout(10.0))
    logger.info("application_startup")
    init_telemetry()
    from app.metrics import power_safety_info
    from app._version import get_version

    power_safety_info.info({"version": get_version(), "language": "python"})
    if not os.environ.get("SECRET_KEY"):
        logger.warning(
            "CRITICAL: SECRET_KEY env var is not set. "
            "CMD uses --workers 2: each worker will generate a DIFFERENT secret_key, "
            "causing intermittent 403 errors. "
            "Set SECRET_KEY in .env or docker secrets."
        )
    await load_state()
    from app.light_service import reconcile_startup_state

    await reconcile_startup_state()
    yield
    await http_client.aclose()
    logger.info("application_shutdown")


from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
from app.config import settings  # noqa: E402

app = FastAPI(lifespan=lifespan)

# Request tracing / structured access logs (raw ASGI — preserves SSE streaming)
app.add_middleware(RequestTracingMiddleware)


# Rate Limiter
def _rate_limit_key(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return get_remote_address(request)


limiter = Limiter(key_func=_rate_limit_key, default_limits=["120/minute"])
app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"status": "error", "msg": "Too many requests", "detail": str(exc)},
    )


# CORS Configuration from env
allowed_origins = [
    origin.strip() for origin in settings.allowed_origins.split(",") if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    nonce = secrets.token_urlsafe(16)
    request.state.nonce = nonce
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
    )
    csp = (
        "default-src 'self'; "
        "img-src 'self' data: https:; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "style-src 'self' 'unsafe-inline' "
        "https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
        "script-src 'self' 'unsafe-inline'; "
        "frame-src https://alerts.in.ua; "
        "connect-src 'self'; "
        "media-src 'self' https://assets.mixkit.co; "
        "object-src 'none'; "
        "form-action 'self'; "
        "base-uri 'self'"
    )
    response.headers.setdefault("Content-Security-Policy", csp)
    if request.url.scheme == "https":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=63072000; includeSubDomains"
        )
    return response


@app.middleware("http")
async def request_duration_middleware(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    duration = time.time() - start_time
    http_requests_total.labels(
        method=request.method,
        endpoint=request.url.path,
        status=str(response.status_code),
    ).inc()
    http_request_duration.labels(
        method=request.method,
        endpoint=request.url.path,
    ).observe(duration)
    return response


templates = Jinja2Templates(directory="templates")
templates.env.cache = None  # Disable cache to bypass unhashable key bug

# Prometheus Metrics
metrics_app = make_asgi_app()
app.mount("/metrics", metrics_app)


# --- SSE Logic ---
class ConnectionManager:
    def __init__(self):
        self.active_connections: list[tuple[asyncio.Queue, str]] = []

    async def connect(self, q: asyncio.Queue, lang: str = "ua"):
        self.active_connections.append((q, lang))
        active_sse_connections.inc()

    def disconnect(self, q: asyncio.Queue):
        self.active_connections = [
            item for item in self.active_connections if item[0] != q
        ]
        active_sse_connections.dec()

    async def broadcast(self, message_ua: dict, message_en: dict):
        for q, lang in self.active_connections:
            msg = message_en if lang == "en" else message_ua
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass


manager = ConnectionManager()


async def broadcast_state_update():
    status_data_ua = await api_status(lang="ua")
    status_data_en = await api_status(lang="en")
    await manager.broadcast(
        {"type": "update", "data": status_data_ua},
        {"type": "update", "data": status_data_en},
    )


# --- Caching ---
CACHE = cachetools.TTLCache(maxsize=100, ttl=60)
cache_lock = asyncio.Lock()


async def cached_fetch(key, func):
    async with cache_lock:
        if key in CACHE:
            return CACHE[key]

        try:
            if asyncio.iscoroutinefunction(func):
                data = await func()
            else:
                data = await asyncio.to_thread(func)
            CACHE[key] = data
            return data
        except Exception as e:
            logger.error("cache_update_error", key=key, error=str(e))
            # TTLCache doesn't keep expired, so we might return None if it fails
            return None


# --- PWA Routes ---


@app.get("/manifest.json")
def manifest():
    return FileResponse(
        "static/manifest.json",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/service-worker.js")
def service_worker():
    return FileResponse(
        "static/service-worker.js",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/version")
def api_version():
    from app._version import get_version

    return {"version": get_version()}


@app.get("/static/{filename:path}")
def serve_static(filename: str):
    # Secure paths
    data_static_base = os.path.abspath(os.path.join(DATA_DIR, "static"))
    code_static_base = os.path.abspath("static")

    data_static = os.path.abspath(os.path.join(data_static_base, filename))
    code_static = os.path.abspath(os.path.join(code_static_base, filename))

    file_path = None
    if data_static.startswith(data_static_base) and os.path.exists(data_static):
        file_path = data_static
    elif code_static.startswith(code_static_base) and os.path.exists(code_static):
        file_path = code_static

    if not file_path:
        raise HTTPException(status_code=404, detail="Not Found")

    headers = {}
    # Disable caching for images to ensure they refresh in PWA/Mobile
    if filename.endswith(".png"):
        headers["Cache-Control"] = (
            "no-store, no-cache, must-revalidate, post-check=0, pre-check=0, max-age=0"
        )
        headers["Pragma"] = "no-cache"
        headers["Expires"] = "0"

    return FileResponse(file_path, headers=headers)


@app.get("/health")
@app.get("/health/live")
def health_live():
    return {"status": "ok"}


@app.get("/health/ready")
async def health_ready():
    data_dir = settings.data_dir
    is_writable = os.access(data_dir, os.W_OK) if os.path.exists(data_dir) else False
    if not is_writable:
        raise HTTPException(status_code=503, detail="Storage not writable")
    return {"status": "ready"}


@app.get("/health/worker")
async def health_worker():
    from app.light_service import is_loop_running

    running = is_loop_running()
    if running:
        return {"status": "ok", "loops_running": True}
    raise HTTPException(status_code=503, detail="Worker loops are not running")


_radiation_cache = {"data": None, "expires_at": 0}


def get_radiation():
    global _radiation_cache
    now = time.time()
    if _radiation_cache["data"] is not None and now < _radiation_cache["expires_at"]:
        return _radiation_cache["data"]

    try:
        import urllib3

        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    except Exception:
        pass

    try:
        r = requests.get(
            "https://air-api.kyivcity.gov.ua/api/sensors/sensors-last-data",
            verify=False,  # nosec B501  (pre-existing: external endpoint presents an untrusted cert)
            timeout=3,
        )
        if r.status_code == 200:
            data = r.json()
            levels = []
            for item in data.get("data", []):
                attr = item.get("attributes", {})
                if attr.get("phenomenon") == "paed":
                    val = attr.get("value")
                    if val is not None:
                        levels.append(float(val))
            if levels:
                avg_level = sum(levels) / len(levels)
                status = "normal" if avg_level <= 0.30 else "warning"
                res = {"status": status, "level": round(avg_level, 2)}
                _radiation_cache["data"] = res
                _radiation_cache["expires_at"] = now + 300
                return res
    except Exception:
        pass

    fallback_url = os.environ.get("RADIATION_FALLBACK_URL")
    if fallback_url:
        try:
            r = requests.get(
                fallback_url,
                timeout=3,
            )
            if r.status_code == 200:
                data = r.json()
                rad = data.get("radiation")
                if (
                    rad
                    and rad.get("status") != "unavailable"
                    and rad.get("level") is not None
                ):
                    _radiation_cache["data"] = rad
                    _radiation_cache["expires_at"] = now + 300
                    return rad
        except Exception:
            pass

    if _radiation_cache["data"] is not None:
        return _radiation_cache["data"]
    return {"status": "unavailable"}


def _read_event_log_raw():
    """Sync: read raw event log from disk (avoids blocking event loop)."""
    if os.path.exists(EVENT_LOG_FILE):
        with open(EVENT_LOG_FILE, "r") as f:
            return json.load(f)
    return []


async def get_power_events_data(limit=5, lang="ua"):
    recent_events = []

    # Default schedule info (wrapped in to_thread to avoid blocking event loop)
    (
        sched_light_now,
        current_end,
        next_range,
        next_duration,
        is_emergency,
    ) = await asyncio.to_thread(get_schedule_context, lang=lang)
    if is_emergency:
        latest_event_text = (
            "• possible emergency outages ⚠️"
            if lang == "en"
            else "• можливі аварійні відключення ⚠️"
        )
    elif (
        "невідомий час" in next_range.lower()
        or "час невідомий" in next_range.lower()
        or "час очікується" in next_range.lower()
        or "no schedule" in next_range.lower()
        or "графік відсутній" in next_range.lower()
        or "невідомо" in next_range.lower()
        or "unknown" in next_range.lower()
    ):
        latest_event_text = (
            f"• {UNKNOWN_ICON} Schedule unknown"
            if lang == "en"
            else f"• {UNKNOWN_ICON} Графік невідомий"
        )
    elif "не плануються" in next_range.lower() or "no outages" in next_range.lower():
        latest_event_text = (
            f"• {PLAN_ICON} No outages scheduled"
            if lang == "en"
            else f"• {PLAN_ICON} Відключення не плануються"
        )
    else:
        prefix = (
            f"• {PLAN_ICON} Next scheduled: "
            if lang == "en"
            else f"• {PLAN_ICON} Наступне планове: "
        )
        latest_event_text = f"{prefix}{next_range}"

    try:
        logs = await asyncio.to_thread(_read_event_log_raw)
        if logs:
            # Calculate durations
            for i in range(len(logs)):
                if i > 0:
                    logs[i]["duration_prev"] = (
                        logs[i]["timestamp"] - logs[i - 1]["timestamp"]
                    )
                else:
                    logs[i]["duration_prev"] = None

            last_logs = logs[-limit:][::-1]

            for log in last_logs:
                ts = log.get("timestamp", 0)
                evt = log.get("event", "unknown")
                dur_sec = log.get("duration_prev")

                dt_str = datetime.fromtimestamp(ts).strftime("%d.%m %H:%M")
                if evt == "up":
                    icon = POWER_UP_ICON
                    text = "Power restored" if lang == "en" else "Світло з'явилося"
                    pre_text = "offline" if lang == "en" else "не було"
                elif evt == "down":
                    icon = POWER_DOWN_ICON
                    text = "Power outage" if lang == "en" else "Світло зникло"
                    pre_text = "online" if lang == "en" else "було"
                else:
                    icon = UNKNOWN_ICON
                    text = (
                        "Power status unknown"
                        if lang == "en"
                        else "Стан світла невідомий"
                    )
                    pre_text = ""

                dur_str = format_duration(dur_sec, lang=lang) if dur_sec else ""

                recent_events.append(
                    {
                        "time": dt_str,
                        "icon": icon,
                        "text": text,
                        "desc": f"({pre_text} {dur_str})" if dur_str else "",
                    }
                )

            # Construct current status text
            await load_state()
            status = state.get("status", "unknown")

            if status not in {"up", "down"}:
                latest_event_text = (
                    f"• {UNKNOWN_ICON} Power status unknown"
                    if lang == "en"
                    else f"• {UNKNOWN_ICON} Стан світла невідомий"
                )
                return latest_event_text, recent_events

            target_evt = "up" if status == "up" else "down"

            # Find the latest log entry that matches current status
            last_match = None
            for log in reversed(logs):
                if log.get("event") == target_evt:
                    last_match = log
                    break

            if not last_match:
                last_match = logs[-1]

            ts = last_match["timestamp"]
            evt = last_match["event"]

            # --- NEW TEXT LOGIC ---
            dev_msg = get_deviation_info(ts, evt == "up", lang=lang)
            dev_line = ""
            if dev_msg:
                if lang == "en":
                    m = re.search(
                        r"(?:Powered ON|Powered OFF)\s+(later|earlier)\s+by\s+(.+)$",
                        dev_msg,
                    )
                    if status == "up":
                        if m:
                            timing = m.group(1)
                            value = m.group(2)
                            dev_line = f"• Restored {value} {timing}"
                        elif "strictly on schedule" in dev_msg:
                            dev_line = "• Restored strictly on schedule"
                    else:
                        if m:
                            timing = m.group(1)
                            value = m.group(2)
                            dev_line = f"• {value} {timing}"
                        elif "strictly on schedule" in dev_msg:
                            dev_line = "• Strictly on schedule"
                else:
                    m = re.search(
                        r"(?:Увімкнули|Вимкнули)\s+(раніше|пізніше)\s+на\s+(.+)$",
                        dev_msg,
                    )
                    if status == "up":
                        if m:
                            timing = m.group(1)
                            value = m.group(2)
                            dev_line = f"• З'явилося на {value} {timing}"
                        elif "точно за графіком" in dev_msg:
                            dev_line = "• З'явилося Точно за графіком"
                    else:
                        if m:
                            timing = m.group(1)
                            value = m.group(2)
                            dev_line = f"• на {value} {timing}"
                        elif "точно за графіком" in dev_msg:
                            dev_line = "• Точно за графіком"

            # Next event prediction
            current_ts = time.time()
            look_for_light = status != "up"  # If currently UP, look for OFF (False)
            next_info = get_next_scheduled_event(current_ts, look_for_light)
            wait_line = ""
            if next_info:
                if status == "up":
                    next_time = next_info["interval"].split("-")[0]
                    wait_line = (
                        f"• Outage at {next_time}"
                        if lang == "en"
                        else f"• Вимкнення о {next_time}"
                    )
                else:
                    wait_line = (
                        f"• Expected at {next_info['interval']}"
                        if lang == "en"
                        else f"• Очікуємо о {next_info['interval']}"
                    )

            if is_emergency:
                latest_event_text = (
                    "• possible emergency outages ⚠️"
                    if lang == "en"
                    else "• можливі аварійні відключення ⚠️"
                )
            elif dev_line and wait_line:
                latest_event_text = f"{dev_line}<br>{wait_line}"
            elif dev_line:
                latest_event_text = f"{dev_line}"
            elif wait_line:
                latest_event_text = f"{wait_line}"
            elif (
                "невідомий час" in next_range.lower()
                or "час невідомий" in next_range.lower()
                or "час очікується" in next_range.lower()
                or "no schedule" in next_range.lower()
                or "графік відсутній" in next_range.lower()
                or "невідомо" in next_range.lower()
                or "unknown" in next_range.lower()
            ):
                latest_event_text = (
                    f"• {UNKNOWN_ICON} Schedule unknown"
                    if lang == "en"
                    else f"• {UNKNOWN_ICON} Графік невідомий"
                )
            elif (
                "не плануються" in next_range.lower()
                or "no outages" in next_range.lower()
            ):
                latest_event_text = (
                    f"• {PLAN_ICON} No outages scheduled"
                    if lang == "en"
                    else f"• {PLAN_ICON} Відключення не плануються"
                )
            else:
                prefix = (
                    f"• {PLAN_ICON} Next scheduled: "
                    if lang == "en"
                    else f"• {PLAN_ICON} Наступне планове: "
                )
                latest_event_text = f"{prefix}{next_range}"

    except Exception as e:
        logger.error("error_reading_events", error=str(e))
        pass

    return latest_event_text, recent_events


DAYS_UA = {
    0: "Понеділок",
    1: "Вівторок",
    2: "Середа",
    3: "Четвер",
    4: "П'ятниця",
    5: "Субота",
    6: "Неділя",
}
DAYS_EN = {
    0: "Monday",
    1: "Tuesday",
    2: "Wednesday",
    3: "Thursday",
    4: "Friday",
    5: "Saturday",
    6: "Sunday",
}


def render_day_schedule_html(slots, date_obj, lang="ua"):
    if not slots:
        return ""

    intervals_on = []
    intervals_off = []
    current_state = slots[0]
    start_idx = 0

    def format_slot_time(idx):
        mins = idx * 30
        h, m = mins // 60, mins % 60
        return f"{h:02d}:{m:02d}"

    for i in range(1, 48):
        if slots[i] != current_state:
            inv = {
                "state": current_state,
                "start": format_slot_time(start_idx),
                "end": format_slot_time(i),
                "duration": (i - start_idx) * 0.5,
            }
            if current_state:
                intervals_on.append(inv)
            else:
                intervals_off.append(inv)
            start_idx = i
            current_state = slots[i]

    # Last interval
    inv = {
        "state": current_state,
        "start": format_slot_time(start_idx),
        "end": "24:00",
        "duration": (48 - start_idx) * 0.5,
    }
    if current_state:
        intervals_on.append(inv)
    else:
        intervals_off.append(inv)

    total_on = sum(1 for s in slots if s) * 0.5
    total_off = 24.0 - total_on

    MONTHS_UA = {
        1: "Січня",
        2: "Лютого",
        3: "Березня",
        4: "Квітня",
        5: "Травня",
        6: "Червня",
        7: "Липня",
        8: "Серпня",
        9: "Вересня",
        10: "Жовтня",
        11: "Листопада",
        12: "Грудня",
    }
    MONTHS_EN = {
        1: "January",
        2: "February",
        3: "March",
        4: "April",
        5: "May",
        6: "June",
        7: "July",
        8: "August",
        9: "September",
        10: "October",
        11: "November",
        12: "December",
    }

    if lang == "en":
        day_title = f"{date_obj.day} {MONTHS_EN[date_obj.month]} ({DAYS_EN[date_obj.weekday()]})"
    else:
        day_title = f"{date_obj.day} {MONTHS_UA[date_obj.month]} ({DAYS_UA[date_obj.weekday()]})"

    def fmt_dur(hours):
        val_str = f"{hours:g}"
        if lang == "ua":
            return val_str.replace(".", ",")
        return val_str

    res = []
    res.append(f"<div class='schedule-date'>{day_title}</div>")
    res.append("<div class='schedule-columns'>")

    # Column ON
    on_header = (
        f"{POWER_UP_ICON} Power ON " if lang == "en" else f"{POWER_UP_ICON} Увімкнення "
    )
    res.append("<div class='schedule-col'>")
    res.append(f"<div class='col-header on'>{on_header}{fmt_dur(total_on)}</div>")
    for inv in intervals_on:
        res.append(
            f"<div class='schedule-line on'><span class='schedule-time'>{inv['start']}</span><span class='time-sep'>-</span><span class='schedule-time'>{inv['end']}</span><span class='schedule-duration'>({fmt_dur(inv['duration'])})</span></div>"
        )
    res.append("</div>")

    # Column OFF
    off_header = (
        f"{POWER_DOWN_ICON} Power OFF "
        if lang == "en"
        else f"{POWER_DOWN_ICON} Вимкнення "
    )
    res.append("<div class='schedule-col'>")
    res.append(f"<div class='col-header off'>{off_header}{fmt_dur(total_off)}</div>")
    for inv in intervals_off:
        res.append(
            f"<div class='schedule-line off'><span class='schedule-time'>{inv['start']}</span><span class='time-sep'>-</span><span class='schedule-time'>{inv['end']}</span><span class='schedule-duration'>({fmt_dur(inv['duration'])})</span></div>"
        )
    res.append("</div>")
    res.append("</div>")
    return "".join(res)


def get_today_schedule_text(lang="ua"):
    try:
        config_path = os.path.join(DATA_DIR, "config.json")
        if not os.path.exists(config_path):
            config_path = "config.json"
        schedule_file = os.path.join(DATA_DIR, "last_schedules.json")
        if not os.path.exists(schedule_file):
            return "No schedule" if lang == "en" else "Графік відсутній"

        with open(schedule_file, "r") as f:
            data = json.load(f)

        now = datetime.now(KYIV_TZ)
        today_str = now.strftime("%Y-%m-%d")
        tomorrow_str = (now + timedelta(days=1)).strftime("%Y-%m-%d")

        # --- SMART SOURCE MERGE (Priority-Aware) ---
        cfg = {}
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        user_priority = (
            cfg.get("advanced", {}).get("data_sources", {}).get("priority", "yasno")
        )
        priority_order = ["yasno", "github"]
        if user_priority in ["yasno", "github"]:
            priority_order = [user_priority] + [
                s for s in priority_order if s != user_priority
            ]

        today_slots = None
        tomorrow_slots = None
        emergency_sources = []

        # 1. First Pass: Try to find any source with actual slots (following priority)
        found_source = None
        for s_name in priority_order:
            src = data.get(s_name)
            if not src:
                continue
            grp = list(src.keys())[0]
            day_data = src[grp].get(today_str)
            if day_data and day_data.get("slots"):
                today_slots = list(day_data["slots"])
                # Also get tomorrow if available from SAME source
                tm_data = src[grp].get(tomorrow_str)
                if tm_data and tm_data.get("slots"):
                    tomorrow_slots = list(tm_data["slots"])

                if day_data.get("status") == "emergency":
                    name = (
                        "YASNO"
                        if s_name == "yasno"
                        else ("DTEK" if lang == "en" else "ДТЕК")
                    )
                    emergency_sources.append(name)

                found_source = s_name
                break

        # Fallback for tomorrow_slots from any other source if missing in primary
        if tomorrow_slots is None:
            for s_name in priority_order:
                if s_name == found_source:
                    continue
                src = data.get(s_name)
                if not src or not isinstance(src, dict):
                    continue
                for grp in src:
                    tm_data = src[grp].get(tomorrow_str)
                    if tm_data and tm_data.get("slots"):
                        tomorrow_slots = list(tm_data["slots"])
                        break
                if tomorrow_slots is not None:
                    break

        # 2. Second Pass: If no slots found, check for emergency in any source
        if today_slots is None:
            for s_name in priority_order:
                src = data.get(s_name)
                if not src:
                    continue
                grp = list(src.keys())[0]
                day_data = src[grp].get(today_str)
                if day_data and day_data.get("status") == "emergency":
                    name = (
                        "YASNO"
                        if s_name == "yasno"
                        else ("DTEK" if lang == "en" else "ДТЕК")
                    )
                    if name not in emergency_sources:
                        emergency_sources.append(name)

        if today_slots is None and not emergency_sources:
            if lang == "en":
                return f"{UNKNOWN_ICON} <b>No schedule</b><br><br>Schedule data is unavailable or not updated yet."
            return f"{UNKNOWN_ICON} <b>Графік відсутній</b><br><br>Дані графіка недоступні або ще не оновлені."

        output = []

        if emergency_sources:
            output.append("<div class='emergency-banner'>")
            title = (
                "⚠️ Emergency outages!" if lang == "en" else "⚠️ Екстрені відключення!"
            )
            desc = (
                "Schedules are currently inactive. Restoration time is unknown."
                if lang == "en"
                else "Графіки наразі не діють. Час увімкнення невідомий."
            )
            src_lbl = "Source: " if lang == "en" else "Джерело: "
            output.append(f"<div class='emergency-title'>{title}</div>")
            output.append(f"<div class='emergency-desc'>{desc}</div>")
            output.append(
                f"<div class='source-label'>{src_lbl}{', '.join(emergency_sources)}</div>"
            )
            output.append("</div>")

        # Render Today
        if today_slots:
            output.append(render_day_schedule_html(today_slots, now, lang=lang))

        # Render Tomorrow
        if tomorrow_slots:
            if any(s is not None for s in tomorrow_slots):
                output.append("<div class='schedule-divider'></div>")
                output.append(
                    render_day_schedule_html(
                        tomorrow_slots, now + timedelta(days=1), lang=lang
                    )
                )

        file_mtime = os.path.getmtime(schedule_file)
        dt_mtime = datetime.fromtimestamp(file_mtime, KYIV_TZ)

        # Only display the source that was actually used for the schedule
        active_sources = []
        if found_source:
            if found_source == "yasno":
                active_sources.append("YASNO")
            elif found_source == "github":
                active_sources.append("DTEK" if lang == "en" else "ДТЕК")
            elif found_source == "custom":
                active_sources.append("Custom URL" if lang == "en" else "Свій URL")

        sources_str = f" [{', '.join(active_sources)}]" if active_sources else ""

        prefix_upd = "Updated: " if lang == "en" else "Оновлено: "
        output.append(
            f"<div class='updated-time'>{prefix_upd}{dt_mtime.strftime('%H:%M')}{sources_str}</div>"
        )

        return "".join(output)
    except Exception as e:
        logger.error("error_building_schedule_text", error=str(e))
        return (
            "Error loading schedule" if lang == "en" else "Помилка завантаження графіка"
        )


async def get_air_quality(lang="ua"):
    try:
        config_path = os.path.join(DATA_DIR, "config.json")
        if not os.path.exists(config_path):
            config_path = "config.json"
        if not os.path.exists(config_path):
            return {"status": "error", "text": "Config missing"}

        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)

        aq_cfg = cfg.get("sources", {}).get("air_quality", {})
        if not aq_cfg:
            return {"status": "error", "text": "AQ source disabled"}

        async def fetch_data():
            history_file = os.path.join(DATA_DIR, "metrics_history.json")
            history_data = []
            if os.path.exists(history_file):
                try:
                    with open(history_file, "r") as f:
                        history_data = json.load(f)
                except Exception:
                    pass

            now_ts = time.time()
            now_dt = datetime.fromtimestamp(now_ts, KYIV_TZ)

            # 24 hours for AQI
            hours_24_dt = []
            for i in range(23, -1, -1):
                hours_24_dt.append(now_dt - timedelta(hours=i))

            # 12 hours for Temp/Hum
            hours_12_dt = []
            for i in range(11, -1, -1):
                hours_12_dt.append(now_dt - timedelta(hours=i))

            history_hourly = []
            history_times = []
            temp_history = []
            hum_history = []

            # Fill AQI (24 bars)
            for h_dt in hours_24_dt:
                hour_metrics = []
                for item in history_data:
                    dt_m = datetime.fromtimestamp(item.get("timestamp", 0), KYIV_TZ)
                    if dt_m.date() == h_dt.date() and dt_m.hour == h_dt.hour:
                        hour_metrics.append(item)

                if hour_metrics:
                    hour_metrics.sort(key=lambda x: x.get("timestamp", 0))
                    latest_m = hour_metrics[-1]
                    history_hourly.append(latest_m.get("aqi", 0))
                else:
                    h_ts = int(h_dt.timestamp())
                    past_metrics = [
                        x for x in history_data if x.get("timestamp", 0) <= h_ts
                    ]
                    if past_metrics:
                        past_metrics.sort(key=lambda x: x.get("timestamp", 0))
                        history_hourly.append(past_metrics[-1].get("aqi", 0))
                    elif history_data:
                        history_hourly.append(history_data[0].get("aqi", 0))
                    else:
                        history_hourly.append(0)

                history_times.append(h_dt.strftime("%H:00"))

            # Fill Temp/Hum (12 bars)
            for h_dt in hours_12_dt:
                hour_metrics = []
                for item in history_data:
                    dt_m = datetime.fromtimestamp(item.get("timestamp", 0), KYIV_TZ)
                    if dt_m.date() == h_dt.date() and dt_m.hour == h_dt.hour:
                        hour_metrics.append(item)

                if hour_metrics:
                    hour_metrics.sort(key=lambda x: x.get("timestamp", 0))
                    latest_m = hour_metrics[-1]
                    temp_history.append(
                        int(round(latest_m.get("temp") or 0))
                        if latest_m.get("temp") is not None
                        else 0
                    )
                    hum_history.append(
                        int(round(latest_m.get("hum") or 0))
                        if latest_m.get("hum") is not None
                        else 0
                    )
                else:
                    h_ts = int(h_dt.timestamp())
                    past_metrics = [
                        x for x in history_data if x.get("timestamp", 0) <= h_ts
                    ]
                    if past_metrics:
                        past_metrics.sort(key=lambda x: x.get("timestamp", 0))
                        last_m = past_metrics[-1]
                        temp_history.append(
                            int(round(last_m.get("temp") or 0))
                            if last_m.get("temp") is not None
                            else 0
                        )
                        hum_history.append(
                            int(round(last_m.get("hum") or 0))
                            if last_m.get("hum") is not None
                            else 0
                        )
                    elif history_data:
                        first_m = history_data[0]
                        temp_history.append(
                            int(round(first_m.get("temp") or 0))
                            if first_m.get("temp") is not None
                            else 0
                        )
                        hum_history.append(
                            int(round(first_m.get("hum") or 0))
                            if first_m.get("hum") is not None
                            else 0
                        )
                    else:
                        temp_history.append(0)
                        hum_history.append(0)

            if history_data:
                latest = history_data[-1]
                aqi = latest.get("aqi", 0)
                temp = latest.get("temp")
                hum = latest.get("hum")
                pm25 = latest.get("pm25", 0)
                pm10 = latest.get("pm10", 0)
                wind_speed = latest.get("wind_speed")
                wind_dir_label = get_wind_label(latest.get("wind_direction"), lang=lang)
            else:
                lat = aq_cfg.get("lat", "50.45")
                lon = aq_cfg.get("lon", "30.52")
                om_url = f"https://air-quality-api.open-meteo.com/v1/air-quality?latitude={lat}&longitude={lon}&current=pm10,pm2_5&hourly=us_aqi&past_days=1"
                seb_id = aq_cfg.get("seb_station", "17095")
                seb_url = f"https://www.saveecobot.com/station/{seb_id}.json"
                w_url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m&hourly=temperature_2m,relative_humidity_2m&past_days=1"

                def fetch_fallback():
                    seb_data = {}
                    try:
                        r_seb = requests.get(
                            seb_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=5
                        )
                        if r_seb.status_code == 200:
                            seb_data = r_seb.json()
                    except Exception:
                        pass

                    pm_data = {}
                    try:
                        pm_data = requests.get(om_url, timeout=5).json()
                    except Exception:
                        pass

                    w_data = {}
                    try:
                        w_data = requests.get(w_url, timeout=5).json()
                    except Exception:
                        pass

                    return seb_data, pm_data, w_data

                seb_data, pm_data, w_data = await asyncio.to_thread(fetch_fallback)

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

                if pm25 is None:
                    pm25 = pm_data.get("current", {}).get("pm2_5", 0) if pm_data else 0
                if pm10 is None:
                    pm10 = pm_data.get("current", {}).get("pm10", 0) if pm_data else 0

                aqi = seb_data.get("aqi")
                if aqi is None:
                    aqi = int(pm25 * 3)
                else:
                    aqi = int(aqi)

                history_hourly = []
                history_times = []
                temp_history = []
                hum_history = []

                if pm_data:
                    aqi_hourly = pm_data.get("hourly", {}).get("us_aqi", [])
                    time_hourly = pm_data.get("hourly", {}).get("time", [])
                    if time_hourly:
                        now_iso = datetime.now(ZoneInfo("UTC")).strftime(
                            "%Y-%m-%dT%H:00"
                        )
                        try:
                            idx = time_hourly.index(now_iso)
                        except ValueError:
                            idx = len(time_hourly) - 1

                        if idx >= 23:
                            recent = aqi_hourly[idx - 23 : idx + 1]
                            recent_times = time_hourly[idx - 23 : idx + 1]
                        else:
                            recent = aqi_hourly[: idx + 1]
                            recent_times = time_hourly[: idx + 1]

                        for i in range(len(recent)):
                            val_h = recent[i] or 0
                            dt = (
                                datetime.fromisoformat(recent_times[i])
                                .replace(tzinfo=ZoneInfo("UTC"))
                                .astimezone(KYIV_TZ)
                            )
                            history_hourly.append(int(val_h))
                            history_times.append(dt.strftime("%H:00"))

                if w_data:
                    temp_hourly = w_data.get("hourly", {}).get("temperature_2m", [])
                    hum_hourly = w_data.get("hourly", {}).get(
                        "relative_humidity_2m", []
                    )
                    w_time_hourly = w_data.get("hourly", {}).get("time", [])
                    if w_time_hourly:
                        now_iso = datetime.now(ZoneInfo("UTC")).strftime(
                            "%Y-%m-%dT%H:00"
                        )
                        try:
                            idx = w_time_hourly.index(now_iso)
                        except ValueError:
                            idx = len(w_time_hourly) - 1

                        if idx >= 11:
                            recent_temp = temp_hourly[idx - 11 : idx + 1]
                            recent_hum = hum_hourly[idx - 11 : idx + 1]
                        else:
                            recent_temp = temp_hourly[: idx + 1]
                            recent_hum = hum_hourly[: idx + 1]

                        for i in range(len(recent_temp)):
                            t_val = recent_temp[i] if recent_temp[i] is not None else 0
                            h_val = recent_hum[i] if recent_hum[i] is not None else 0
                            try:
                                t_val = int(round(float(t_val)))
                            except Exception:
                                pass
                            try:
                                h_val = int(round(float(h_val)))
                            except Exception:
                                pass
                            temp_history.append(t_val)
                            hum_history.append(h_val)

                temp = (
                    seb_temp
                    if seb_temp is not None
                    else (
                        w_data.get("current", {}).get("temperature_2m")
                        if w_data
                        else None
                    )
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
                wind_speed = (
                    w_data.get("current", {}).get("wind_speed_10m") if w_data else None
                )
                wind_dir_label = (
                    get_wind_label(
                        w_data.get("current", {}).get("wind_direction_10m"), lang=lang
                    )
                    if w_data
                    else "-"
                )

            if temp is not None:
                try:
                    temp = int(round(float(temp)))
                except Exception:
                    pass
            if hum is not None:
                try:
                    hum = int(round(float(hum)))
                except Exception:
                    pass

            status = "ok"
            status_text = "Good" if lang == "en" else "Низький"
            if aqi > 50:
                status = "warning"
                status_text = "Moderate" if lang == "en" else "Помірне"
            if aqi > 100:
                status = "danger"
                status_text = "Unhealthy" if lang == "en" else "Високе"

            loc_name = aq_cfg.get("location_name", "Київ")
            if lang == "en" and loc_name == "Київ":
                loc_name = "Kyiv"

            return {
                "aqi": aqi,
                "history_hourly": history_hourly,
                "history_times": history_times,
                "temp_history": temp_history,
                "hum_history": hum_history,
                "status": status,
                "text": status_text,
                "pm25": pm25,
                "pm10": pm10,
                "temp": temp,
                "hum": hum,
                "wind_speed": wind_speed,
                "wind_dir": wind_dir_label,
                "location": loc_name,
            }

        return await cached_fetch(f"air_quality_{lang}", fetch_data)
    except Exception as e:
        logger.error("aq_error", error=str(e))
        err_msg = "Data unavailable" if lang == "en" else "Дані відсутні"
        return {"status": "error", "text": err_msg}


def get_wind_label(deg, lang="ua"):
    if deg is None:
        return "-"
    if lang == "en":
        labels = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    else:
        labels = ["Пн", "ПнСх", "Сх", "ПдСх", "Пд", "ПдЗх", "Зх", "ПнЗх"]
    return labels[int((deg + 22.5) % 360 / 45)]


@app.get("/")
def index(request: Request):
    # Force dark theme preference for the dashboard
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"nonce": request.state.nonce},
    )


@app.get("/robots.txt")
def robots_txt():
    content = "User-agent: *\nDisallow: /admin\nDisallow: /api/\nAllow: /\n\nSitemap: https://power.srvrs.top/sitemap.xml"
    return PlainTextResponse(content)


@app.get("/sitemap.xml")
def sitemap_xml():
    content = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>https://power.srvrs.top/</loc>
    <changefreq>hourly</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>"""
    return Response(content=content, media_type="application/xml")


@app.get("/admin")
def admin_panel(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={"nonce": request.state.nonce},
    )


_api_status_cache = None
_api_status_cache_time = 0.0
_API_STATUS_CACHE_TTL = 3  # seconds


def _read_group_name() -> str:
    """Sync: read group name from config.json (avoids blocking event loop)."""
    config_path = os.path.join(DATA_DIR, "config.json")
    if not os.path.exists(config_path):
        config_path = "config.json"
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
            groups = cfg.get("settings", {}).get("groups", [])
            if groups:
                return groups[0].replace("GPV", "")
    return "---"


def _valid_schedule_slots(value) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 48
        and all(isinstance(slot, bool) for slot in value)
    )


def _read_schedule_slots_with_status() -> tuple[list, bool]:
    """Sync: read current day schedule slots from last_schedules.json."""
    now = datetime.now(KYIV_TZ)
    date_str = now.strftime("%Y-%m-%d")
    slots = [True] * 48
    schedule_known = False
    sched_file = os.path.join(DATA_DIR, "last_schedules.json")
    if os.path.exists(sched_file):
        try:
            with open(sched_file, "r") as f:
                s_data = json.load(f)
                merged = None
                for src in ["github", "yasno"]:
                    s = s_data.get(src)
                    if not s:
                        continue
                    g_key = list(s.keys())[0]
                    day_data = s.get(g_key, {}).get(date_str, {}).get("slots")
                    if _valid_schedule_slots(day_data):
                        if merged is None:
                            merged = list(day_data)
                        else:
                            for i in range(min(len(merged), len(day_data))):
                                if day_data[i] is False:
                                    merged[i] = False
                if merged is not None:
                    slots = merged
                    schedule_known = True
        except Exception:
            pass
    return slots, schedule_known


def _read_schedule_slots() -> list:
    """Return slots only for legacy callers that do not need availability metadata."""
    slots, _ = _read_schedule_slots_with_status()
    return slots


@app.get("/api/status")
async def api_status(lang: str = "ua"):
    global _api_status_cache, _api_status_cache_time
    now = time.time()
    if (
        _api_status_cache is not None
        and (now - _api_status_cache_time) < _API_STATUS_CACHE_TTL
    ):
        return _api_status_cache

    await load_state()
    current_status = state.get("status", "unknown")
    # Ensure we return strictly "on" or "off" for UI icons
    ui_light_state = "on" if current_status == "up" else "off"
    light_state = (
        current_status if current_status in {"up", "down", "unknown"} else "unknown"
    )

    latest_event_text, recent_events = await get_power_events_data(lang=lang)
    schedule_text = await asyncio.to_thread(get_today_schedule_text, lang=lang)

    # Dashboard toggles
    show_aq = get_advanced_setting("dashboard", "show_aq", True)
    show_rad = get_advanced_setting("dashboard", "show_radiation", True)
    show_graphs = get_advanced_setting("dashboard", "show_temp_graph", True)
    show_charts = get_advanced_setting("dashboard", "show_charts", True)

    aq_data = await get_air_quality(lang=lang) if show_aq else None
    rad_data = get_radiation() if show_rad else None
    alert_data = await asyncio.to_thread(get_air_raid_alert)

    # Extract group name
    group_name = await asyncio.to_thread(_read_group_name)

    # Extra: get raw slots for graph bar
    slots, schedule_known = await asyncio.to_thread(_read_schedule_slots_with_status)

    from app._version import get_version

    version = get_version()

    result = {
        "light": ui_light_state,
        "light_state": light_state,
        "light_event": latest_event_text,
        "recent_events": recent_events,
        "schedule_text": schedule_text,
        "schedule_slots": slots,
        "schedule_known": schedule_known,
        "aqi": aq_data,
        "radiation": rad_data,
        "alert": alert_data,
        "group": group_name,
        "show_graphs": show_graphs,
        "show_charts": show_charts,
        "pending_confirmation": state.get("pending_confirmation", False),
        "timestamp": datetime.now(KYIV_TZ).strftime("%H:%M:%S"),
        "version": version,
    }
    _api_status_cache = result
    _api_status_cache_time = time.time()
    return result


# --- Web Push API ---
@app.get("/api/push/vapid-key")
def get_vapid_key():
    return {"publicKey": VAPID_PUBLIC_KEY}


@app.post("/api/push/subscribe")
@limiter.limit("10/minute")
async def push_subscribe(request: Request, data: PushSubscribePayload):
    sub_dict = data.subscription.model_dump(exclude_none=True)
    prefs_dict = data.prefs.model_dump() if data.prefs is not None else None
    saved_prefs = await asyncio.to_thread(save_subscription, sub_dict, prefs_dict)
    return {"status": "ok", "prefs": saved_prefs}


@app.post("/api/push/preferences")
@limiter.limit("20/minute")
async def push_update_preferences(request: Request, data: PushPreferencesUpdateRequest):
    saved_prefs = await asyncio.to_thread(
        update_subscription_prefs, data.endpoint, data.prefs.model_dump()
    )
    if saved_prefs is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    return {"status": "ok", "prefs": saved_prefs}


@app.post("/api/push/unsubscribe")
@limiter.limit("10/minute")
async def push_unsubscribe(request: Request, data: PushUnsubscribeRequest):
    await asyncio.to_thread(remove_subscription, data.endpoint)
    return {"status": "ok"}


@app.get("/api/push/{key}")
@app.get("/api/ping/{key}")
async def push_api(
    key: str,
    background_tasks: BackgroundTasks,
    voltage: Optional[str] = Query(default=None),
    avg_voltage: Optional[str] = Query(default=None),
    x_secret_key: str = Header(None, alias="X-Secret-Key"),
):
    secret_key = x_secret_key or key
    actual_key = state.get("secret_key")
    if (
        not secret_key
        or not actual_key
        or not secrets.compare_digest(secret_key, actual_key)
    ):
        return JSONResponse({"status": "error", "msg": "invalid_key"}, status_code=403)

    current_time = time.time()
    norm_voltage = normalize_grid_voltage(voltage)
    norm_avg_voltage = normalize_grid_voltage(avg_voltage)

    async with state_mgr:
        await load_state()  # Reload to get latest changes from other workers
        previous_status = state.get("status", "unknown")
        state["last_seen"] = current_time
        state["safety_net_pending"] = False  # Reset on heartbeat
        state["safety_net_sent_at"] = 0  # Reset on heartbeat
        state["safety_net_triggered_for"] = 0  # Reset on heartbeat
        if norm_voltage is not None:
            try:
                recorded_v = await record_voltage_sample_async(
                    norm_voltage, current_time, data_dir=DATA_DIR
                )
            except OSError as exc:
                logger.warning("voltage_telemetry_record_failed", error=str(exc))
                recorded_v = None
            if recorded_v is not None:
                state["last_voltage_v"] = recorded_v
                state["last_voltage_at"] = current_time

        # If we are already UP, we do nothing to the status
        if previous_status == "up":
            pass
        elif previous_status == "down":
            logger.info("push_api_status_change", prev=previous_status, new="up")
            state["status"] = "up"
            state["came_up_at"] = current_time
            await log_event("up", current_time)

            # Quiet Mode check: skip message if status is 'quiet' or mode is 'forced_on'
            is_quiet = (
                state.get("quiet_status") == "quiet"
                or state.get("quiet_mode") == "forced_on"
            )
            if is_quiet:
                logger.info("Quiet mode active: Skipping 'Light Up' Telegram message.")
            else:
                msg = format_event_message(
                    True,
                    current_time,
                    state.get("went_down_at", 0),
                    avg_voltage=norm_avg_voltage,
                    live_voltage=norm_voltage,
                )
                background_tasks.add_task(_safe_send_telegram, msg)
                background_tasks.add_task(
                    _safe_send_push_notification,
                    "⚡ Світло з'явилось!",
                    msg.split("\n")[0] if msg else "Електропостачання відновлено",
                )
            background_tasks.add_task(broadcast_state_update)
        elif previous_status in ("unknown", "startup_reconciliation"):
            logger.info(
                "push_api_status_change",
                prev=previous_status,
                new="up",
                msg="Cold start or stale restart reconciliation, no telegram alert",
            )
            state["status"] = "up"
            state["came_up_at"] = current_time
            state.pop("startup_reconciliation", None)
            # Only log event internally, don't spam telegram on system restart
            await log_event("up", current_time)
            background_tasks.add_task(broadcast_state_update)

        await save_state()

    return {
        "status": "ok",
        "msg": "heartbeat_received",
        "timestamp": datetime.now(KYIV_TZ).strftime("%H:%M:%S"),
    }


@app.get("/api/confirm-outage/{action}/{key}")
async def confirm_outage_api(action: str, key: str, background_tasks: BackgroundTasks):
    actual_key = state.get("secret_key")
    if not key or not actual_key or not secrets.compare_digest(key, actual_key):
        return JSONResponse({"status": "error", "msg": "invalid_key"}, status_code=403)

    async with state_mgr:
        await load_state()
        if not state.get("pending_confirmation"):
            return {"status": "ok", "msg": "no_pending_confirmation"}

        if action == "confirm":
            state["quiet_status"] = "active"
            state["pending_confirmation"] = False
            state["safety_net_pending"] = False
            down_time = state.get("went_down_at", time.time())
            msg = format_event_message(False, down_time, state.get("came_up_at", 0))
            background_tasks.add_task(_safe_send_telegram, msg)
            background_tasks.add_task(
                _safe_send_push_notification,
                "⚡ Відключення підтверджено",
                msg.split("\n")[0] if msg else "Електропостачання відсутнє",
            )
            background_tasks.add_task(broadcast_state_update)
        elif action == "ignore":
            state["pending_confirmation"] = False
            background_tasks.add_task(broadcast_state_update)

        await save_state()

    return {"status": "ok", "action": action}


@app.get("/api/down/{key}")
async def down_api(
    key: str,
    background_tasks: BackgroundTasks,
    x_secret_key: str = Header(None, alias="X-Secret-Key"),
):
    secret_key = x_secret_key or key
    actual_key = state.get("secret_key")
    if (
        not secret_key
        or not actual_key
        or not secrets.compare_digest(secret_key, actual_key)
    ):
        return JSONResponse({"status": "error", "msg": "invalid_key"}, status_code=403)

    current_time = time.time()

    async with state_mgr:
        await load_state()
        previous_status = state.get("status", "unknown")

        if previous_status == "up" or previous_status == "unknown":
            state["status"] = "down"
            state["went_down_at"] = current_time
            state["quiet_status"] = "active"
            await log_event("down", current_time)

            logger.info(
                "Manual down API called: forcing quiet mode off and sending 'Light Down' message."
            )
            msg = format_event_message(False, current_time, state.get("came_up_at", 0))
            background_tasks.add_task(_safe_send_telegram, msg)
            background_tasks.add_task(
                _safe_send_push_notification,
                "⚡ Світло зникло!",
                msg.split("\n")[0] if msg else "Електропостачання відсутнє",
            )
            background_tasks.add_task(broadcast_state_update)

        await save_state()

    return {
        "status": "ok",
        "msg": "manual_down_received",
        "timestamp": datetime.now(KYIV_TZ).strftime("%H:%M:%S"),
    }


@app.post("/api/tg/webhook")
@limiter.limit("60/minute")
async def tg_webhook(
    request: Request,
    data: dict = Body(None),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    x_secret: str = Header(None, alias="X-Telegram-Bot-Api-Secret-Token"),
):
    webhook_secret = settings.telegram_webhook_secret
    if not webhook_secret:
        logger.warning("telegram_webhook_secret_not_configured")
        return PlainTextResponse("Webhook secret not configured", status_code=503)
    if not x_secret or not secrets.compare_digest(x_secret, webhook_secret):
        return PlainTextResponse("Unauthorized", status_code=403)

    if not data:
        return PlainTextResponse("OK")

    if "callback_query" in data:
        cb = data["callback_query"]
        cb_data = cb.get("data", "")
        msg_id = cb.get("message", {}).get("message_id")
        chat_id = cb.get("message", {}).get("chat", {}).get("id")

        if cb_data.startswith("confirm_down_"):
            async with state_mgr:
                await load_state()
                state["quiet_status"] = "active"
                state["pending_confirmation"] = False
                state["safety_net_pending"] = False

                # Send the public Telegram alert
                try:
                    timestamp = float(cb_data.split("_")[-1])
                except Exception:
                    timestamp = time.time()

                msg = format_event_message(False, timestamp, state.get("came_up_at", 0))
                background_tasks.add_task(_safe_send_telegram, msg)
                background_tasks.add_task(broadcast_state_update)

                # Update status
                state["status"] = "down"
                state["went_down_at"] = timestamp
                await log_event("down", timestamp)
                await save_state()

            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/answerCallbackQuery",
                {"callback_query_id": cb["id"], "text": "⚡ Підтверджено"},
            )
            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/editMessageText",
                {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": "⚡ Світло зникло (Підтверджено)",
                },
            )

        elif cb_data.startswith("ignore_down_"):
            async with state_mgr:
                await load_state()
                state["pending_confirmation"] = False
                await save_state()

            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/answerCallbackQuery",
                {"callback_query_id": cb["id"], "text": "Ігноровано"},
            )
            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/editMessageText",
                {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": "🟢 Збій / Роботи (Ігноровано)",
                },
            )

        elif cb_data.startswith("sn_tech_"):
            timestamp = cb_data.split("_")[-1]
            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/editMessageText",
                {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": "🛠 На скільки часу вимкнути моніторинг?",
                    "reply_markup": {
                        "inline_keyboard": [
                            [
                                {
                                    "text": "5 хв",
                                    "callback_data": f"mute_5_{timestamp}",
                                },
                                {
                                    "text": "15 хв",
                                    "callback_data": f"mute_15_{timestamp}",
                                },
                                {
                                    "text": "30 хв",
                                    "callback_data": f"mute_30_{timestamp}",
                                },
                            ],
                            [
                                {
                                    "text": "1 год",
                                    "callback_data": f"mute_60_{timestamp}",
                                },
                                {
                                    "text": "2 год",
                                    "callback_data": f"mute_120_{timestamp}",
                                },
                            ],
                            [
                                {
                                    "text": "⬅️ Назад",
                                    "callback_data": f"sn_back_{timestamp}",
                                }
                            ],
                        ]
                    },
                },
            )

        elif cb_data.startswith("mute_"):
            parts = cb_data.split("_")
            minutes = int(parts[1])
            async with state_mgr:
                await load_state()
                state["muted_until"] = time.time() + (minutes * 60)
                state["safety_net_pending"] = False
                await save_state()

            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/answerCallbackQuery",
                {
                    "callback_query_id": cb["id"],
                    "text": f"🛠 Моніторинг вимкнено на {minutes} хв",
                },
            )

            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/editMessageText",
                {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": f"🛠 Технічний збій. Моніторинг призупинено до {datetime.fromtimestamp(state['muted_until'], KYIV_TZ).strftime('%H:%M')}",
                },
            )

        elif cb_data.startswith("sn_dontknow_"):
            async with state_mgr:
                await load_state()
                state["safety_net_pending"] = False
                await save_state()

            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/answerCallbackQuery",
                {"callback_query_id": cb["id"], "text": "Чекаємо 3 хв"},
            )
            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/editMessageText",
                {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": "Невідомо. Чекаємо стандартний таймаут 3 хвилини.",
                },
            )

        elif cb_data.startswith("sn_down_"):
            # Confirm DOWN instantly
            async with state_mgr:
                await load_state()
                state["safety_net_pending"] = False
                state["quiet_status"] = "active"
                state["status"] = "down"

                # Apply standard correction (last_seen + configured interval)
                last_seen = state.get("last_seen", time.time())
                down_time_ts = last_seen + get_push_interval()

                state["went_down_at"] = down_time_ts
                await log_event("down", down_time_ts)

                msg = format_event_message(
                    False, down_time_ts, state.get("came_up_at", 0)
                )
                background_tasks.add_task(_safe_send_telegram, msg)
                background_tasks.add_task(broadcast_state_update)
                await save_state()

            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/answerCallbackQuery",
                {"callback_query_id": cb["id"], "text": "⚡ Підтверджено зникнення"},
            )
            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/editMessageText",
                {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": "⚡ Світло зникло (Підтверджено адміном)",
                },
            )

        elif cb_data.startswith("sn_back_"):
            timestamp = cb_data.split("_")[-1]
            msg = "🚨 <b>SAFETY NET: ВТРАТА ПУША!</b>\n\nВже 35 сек немає зв'язку. Що сталося?"
            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/editMessageText",
                {
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": msg,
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
                            [
                                {
                                    "text": "Не знаю!",
                                    "callback_data": f"sn_dontknow_{timestamp}",
                                }
                            ],
                        ]
                    },
                },
            )
            background_tasks.add_task(
                _async_telegram_post,
                f"https://api.telegram.org/bot{get_telegram_token()}/answerCallbackQuery",
                {"callback_query_id": cb["id"], "text": "Назад"},
            )

    return PlainTextResponse("OK")


# --- Admin APIs ---


def check_admin_token(request: Request) -> bool:
    admin_token = state.get("admin_token")
    if not admin_token:
        return False

    t = request.headers.get("X-Admin-Token")
    if not t:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            t = auth_header[7:].strip()

    if not t:
        query_token = request.query_params.get("token") or request.query_params.get("t")
        if query_token:
            t = query_token
            logger.warning(
                "query_param_admin_auth_deprecated",
                path=request.url.path,
                msg="Admin authentication via query parameter is deprecated. Use X-Admin-Token or Authorization: Bearer header instead.",
            )

    if not t or not secrets.compare_digest(t, admin_token):
        return False
    return True


def _mask_token(token: str) -> str:
    if not token:
        return "***"
    if len(token) <= 8:
        return "***"
    return token[:4] + "****" + token[-4:]


@app.get("/api/admin/data")
@limiter.limit("60/minute")
async def admin_data(request: Request):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    config_path = os.path.join(DATA_DIR, "config.json")
    if not os.path.exists(config_path):
        config_path = "config.json"
    config = {}
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)

    await load_state()

    logs = []
    if os.path.exists(EVENT_LOG_FILE):
        with open(EVENT_LOG_FILE, "r") as f:
            logs = json.load(f)

    from app._version import get_version

    version = get_version()

    admin_token = state.get("admin_token", "")
    token_fingerprint = ""
    if admin_token:
        token_fingerprint = (
            f"sha256:{hashlib.sha256(admin_token.encode('utf-8')).hexdigest()[:16]}"
        )

    safe_state = {k: v for k, v in state.items() if k not in ("admin_token",)}
    from app.locations import (
        GITHUB_SCHEDULE_REGIONS,
        YASNO_OPERATORS,
        get_public_city_presets,
    )

    return {
        "config": config,
        "state": safe_state,
        "logs": logs[-20:][::-1],  # Last 20, newest first
        "version": version,
        "presets": {
            "cities": get_public_city_presets(),
            "yasno_operators": YASNO_OPERATORS,
            "github_regions": GITHUB_SCHEDULE_REGIONS,
        },
        "env": {
            "telegram_bot_token_masked": _mask_token(get_telegram_token()),
            "telegram_channel_id": get_telegram_channel_id_cfg(),
            "admin_token_masked": _mask_token(admin_token),
            "has_admin_token": bool(admin_token),
            "token_fingerprint": token_fingerprint,
        },
    }


@app.get("/api/admin/observability")
@limiter.limit("60/minute")
async def admin_observability(request: Request):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )
    from app.observability import get_observability_snapshot

    snapshot = get_observability_snapshot(200)
    return {"status": "ok", **snapshot}


@app.post("/api/admin/config")
@limiter.limit("30/minute")
async def admin_config_post(request: Request, new_config: AdminConfigRequest):
    global _api_status_cache, _api_status_cache_time
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    try:
        validated_config = new_config.get_app_config().model_dump(
            exclude_unset=False, by_alias=True
        )

        # Sanitize masked telegram bot token so it never overwrites real credentials
        if validated_config.get("settings", {}).get("telegram_bot_token"):
            token_val = validated_config["settings"]["telegram_bot_token"]
            if "*" in token_val or "..." in token_val:
                from app.config_runtime import get_config

                existing_cfg = get_config()
                existing_val = existing_cfg.get("settings", {}).get(
                    "telegram_bot_token", ""
                )
                if (
                    existing_val
                    and "*" not in existing_val
                    and "..." not in existing_val
                ):
                    validated_config["settings"]["telegram_bot_token"] = existing_val
                else:
                    validated_config["settings"]["telegram_bot_token"] = ""

        # Create auto-backup before saving
        await asyncio.to_thread(create_backup, "auto_before_save")

        config_path = os.path.join(DATA_DIR, "config.json")

        def save_config():
            StorageUtils.save_json_sync(config_path, validated_config)

        await asyncio.to_thread(save_config)

        # Clear cache to reflect changes immediately (AQ, alerts, etc.)
        async with cache_lock:
            CACHE.clear()
        _api_status_cache = None
        _api_status_cache_time = 0.0

        # Invalidate worker config cache so it picks up changes
        from app.config_runtime import invalidate_config_cache

        invalidate_config_cache()

        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Error reloading config: {e}")
        return JSONResponse(
            {"status": "error", "msg": "Internal server error"}, status_code=500
        )


@app.post("/api/admin/quiet/mode")
@limiter.limit("30/minute")
async def admin_quiet_mode(request: Request, data: QuietModeRequest):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    mode = data.mode
    unmute = data.unmute

    if mode not in ["auto", "forced_on", "forced_off"]:
        return JSONResponse({"status": "error", "msg": "Invalid mode"}, status_code=400)

    async with state_mgr:
        await load_state()
        state["quiet_mode"] = mode
        if unmute:
            state["muted_until"] = 0
            state["safety_net_pending"] = False
        await save_state()
    # Immediately recalculate actual status
    await update_quiet_status()
    return {"status": "ok"}


@app.post("/api/admin/safety_net/react")
@limiter.limit("30/minute")
async def admin_safety_net_react(
    request: Request,
    data: SafetyNetReactRequest,
    background_tasks: BackgroundTasks = BackgroundTasks(),
):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    action = data.action
    value = data.value

    async with state_mgr:
        await load_state()
        if action == "down":
            state["safety_net_pending"] = False
            state["status"] = "down"
            # Apply standard correction (last_seen + configured interval)
            last_seen = state.get("last_seen", time.time())
            down_time_ts = last_seen + get_push_interval()
            state["went_down_at"] = down_time_ts
            await log_event("down", down_time_ts)
            msg = format_event_message(False, down_time_ts, state.get("came_up_at", 0))
            background_tasks.add_task(_safe_send_telegram, msg)
            background_tasks.add_task(broadcast_state_update)

        elif action == "tech":
            minutes = int(value or 30)
            state["muted_until"] = time.time() + (minutes * 60)
            state["safety_net_pending"] = False

        elif action == "dontknow":
            state["safety_net_pending"] = False

        elif action == "confirm":
            state["quiet_status"] = "active"
            state["pending_confirmation"] = False
            state["safety_net_pending"] = False
            down_time = state.get("went_down_at", time.time())
            msg = format_event_message(False, down_time, state.get("came_up_at", 0))
            background_tasks.add_task(_safe_send_telegram, msg)
            background_tasks.add_task(broadcast_state_update)

        elif action == "ignore":
            state["pending_confirmation"] = False
            background_tasks.add_task(broadcast_state_update)

        await save_state()

    return {"status": "ok"}


@app.post("/api/admin/logs/add")
@limiter.limit("30/minute")
async def admin_logs_add(request: Request, data: LogAddRequest):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    event = data.event
    timestamp = data.timestamp

    if not event or not timestamp:
        return JSONResponse(
            {"status": "error", "msg": "Missing event or timestamp"}, status_code=400
        )

    try:
        await log_event(event, float(timestamp))
        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Error logging event: {e}")
        return JSONResponse(
            {"status": "error", "msg": "Internal server error"}, status_code=500
        )


@app.delete("/api/admin/logs/{timestamp}")
@limiter.limit("30/minute")
async def admin_logs_delete(request: Request, timestamp: float):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    try:
        if os.path.exists(EVENT_LOG_FILE):
            with open(EVENT_LOG_FILE, "r") as f:
                logs = json.load(f)

            new_logs = [
                log for log in logs if abs(log.get("timestamp", 0) - timestamp) > 0.1
            ]

            async with state_mgr:
                await StorageUtils.save_json_async(EVENT_LOG_FILE, new_logs)

        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Error deleting log: {e}")
        return JSONResponse(
            {"status": "error", "msg": "Internal server error"}, status_code=500
        )


@app.post("/api/admin/service/restart")
@limiter.limit("5/minute")
async def admin_service_restart(
    request: Request, background_tasks: BackgroundTasks = BackgroundTasks()
):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    try:
        # In Docker: restart is handled by the orchestrator, not systemctl.
        # Return a warning so the admin panel knows to restart the container manually.
        return {
            "status": "ok",
            "msg": "Running in Docker — restart container manually",
        }
    except Exception as e:
        logger.error(f"Error restarting services: {e}")
        return JSONResponse(
            {"status": "error", "msg": "Internal server error"}, status_code=500
        )


@app.post("/api/admin/schedules/sync")
@limiter.limit("5/minute")
async def admin_schedules_sync(
    request: Request, background_tasks: BackgroundTasks = BackgroundTasks()
):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    try:
        background_tasks.add_task(sync_schedules)
        return {"status": "ok", "msg": "Sync triggered"}
    except Exception as e:
        logger.error(f"Error syncing schedules: {e}")
        return JSONResponse(
            {"status": "error", "msg": "Internal server error"}, status_code=500
        )


@app.get("/api/admin/backups")
@limiter.limit("60/minute")
async def admin_backups_list(request: Request):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )
    return await asyncio.to_thread(list_backups)


@app.post("/api/admin/backups/create")
@limiter.limit("10/minute")
async def admin_backups_create(request: Request):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )
    name = await asyncio.to_thread(create_backup, "manual")
    return {"status": "ok", "name": name}


@app.post("/api/admin/backups/restore")
@limiter.limit("10/minute")
async def admin_backups_restore(request: Request, data: RestoreBackupRequest):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )
    filename = data.filename

    success, msg = await asyncio.to_thread(restore_backup, filename)
    if success:
        return {"status": "ok", "msg": "Restored successfully. Restarting services..."}
    else:
        return JSONResponse({"status": "error", "msg": msg}, status_code=500)


@app.post("/api/admin/security/regen_push_key")
@limiter.limit("5/minute")
async def admin_regen_push_key(request: Request):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    async with state_mgr:
        await load_state()
        new_key = secrets.token_urlsafe(16)
        state["secret_key"] = new_key
        await save_state()

    return {"status": "ok", "new_key": new_key}


@app.post("/api/admin/security/regen_admin_token")
@limiter.limit("5/minute")
async def admin_regen_token(request: Request):
    if not check_admin_token(request):
        return JSONResponse(
            {"status": "error", "msg": "Access Denied"}, status_code=403
        )

    async with state_mgr:
        await load_state()
        new_token = secrets.token_urlsafe(16)
        state["admin_token"] = new_token
        await save_state()

    return {"status": "ok", "new_token": new_token}


@app.get("/api/status/stream")
async def status_stream(request: Request, lang: str = "ua"):
    async def event_generator():
        q = asyncio.Queue(maxsize=100)
        await manager.connect(q, lang)
        try:
            # Initial burst
            initial_data = await api_status(lang=lang)
            yield {
                "event": "update",
                "data": json.dumps({"type": "update", "data": initial_data}),
            }

            while True:
                if await request.is_disconnected():
                    break
                try:
                    message = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield {"event": "update", "data": json.dumps(message)}
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "keep-alive"}
        finally:
            manager.disconnect(q)

    return EventSourceResponse(event_generator())


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="0.0.0.0", port=5050)
