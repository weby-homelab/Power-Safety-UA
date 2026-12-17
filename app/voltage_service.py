import asyncio
import datetime
from decimal import ROUND_HALF_UP, Decimal
import fcntl
import json
import math
import os
import time
from typing import Any

import structlog

from app.paths import DATA_DIR
from app.reports.common import KYIV_TZ
from app.storage import StorageUtils

logger = structlog.get_logger(__name__)

MIN_VALID_GRID_VOLTAGE_V = 50.0
MAX_VALID_GRID_VOLTAGE_V = 350.0
DEFAULT_VOLTAGE_RETENTION_DAYS = 14

VOLTAGE_CRITICAL_LOW_V = 170
VOLTAGE_NORMAL_MIN_V = 207
VOLTAGE_NORMAL_MAX_V = 253
VOLTAGE_CRITICAL_HIGH_V = 265


def normalize_grid_voltage(value: Any) -> float | None:
    """Validate and round grid voltage (V), returning None for invalid or off-grid readings."""
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    if numeric < MIN_VALID_GRID_VOLTAGE_V or numeric > MAX_VALID_GRID_VOLTAGE_V:
        return None
    return round(numeric, 1)


def round_voltage_value(value: float) -> int:
    """Round voltage to the nearest whole volt using ROUND_HALF_UP."""
    return int(
        Decimal(f"{float(value):.4f}").quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )


def format_voltage_value(value: float) -> str:
    """Format voltage rounded to the nearest whole volt."""
    return str(round_voltage_value(value))


def get_voltage_status(value: float) -> tuple[str, str]:
    """Classify grid voltage by DSTU EN 50160 (230 V +/-10%) into (icon, label)."""
    v = round_voltage_value(value)
    if v < VOLTAGE_CRITICAL_LOW_V or v > VOLTAGE_CRITICAL_HIGH_V:
        return ("✴️", "Напруга критична")
    if v < VOLTAGE_NORMAL_MIN_V:
        return ("⚠️", "Напруга нижче норми")
    if v > VOLTAGE_NORMAL_MAX_V:
        return ("⚠️", "Напруга вище норми")
    return ("✅", "Напруга в нормі")


def format_voltage_status_line(
    value: float, *, suffix: str = "", approx: bool = False
) -> str:
    """Format human-friendly voltage status line for Telegram messages."""
    icon, label = get_voltage_status(value)
    prefix = "~" if approx else ""
    return f"{icon} {label}{suffix}: {prefix}{format_voltage_value(value)} В"


def get_daily_voltage_status(
    min_v: float, max_v: float, avg_v: float
) -> tuple[str, str]:
    """Classify full-day min/max grid voltage range into (icon, label)."""
    min_int = round_voltage_value(min_v)
    max_int = round_voltage_value(max_v)
    if min_int < VOLTAGE_CRITICAL_LOW_V or max_int > VOLTAGE_CRITICAL_HIGH_V:
        return ("✴️", "Напруга критична")
    if min_int < VOLTAGE_NORMAL_MIN_V and max_int > VOLTAGE_NORMAL_MAX_V:
        return ("⚠️", "Напруга нестабільна")
    if min_int < VOLTAGE_NORMAL_MIN_V:
        return ("⚠️", "Напруга нижче норми")
    if max_int > VOLTAGE_NORMAL_MAX_V:
        return ("⚠️", "Напруга вище норми")
    return ("✅", "Напруга в нормі")


def _history_paths(data_dir: str = DATA_DIR) -> tuple[str, str]:
    history_path = os.path.join(data_dir, "voltage_history.json")
    lock_path = os.path.join(data_dir, "voltage_history.lock")
    return history_path, lock_path


def _parse_valid_entries(raw: Any) -> list[dict[str, float]]:
    if not isinstance(raw, list):
        return []
    entries: list[dict[str, float]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        ts = item.get("timestamp")
        if not isinstance(ts, (int, float)) or isinstance(ts, bool):
            continue
        ts_f = float(ts)
        if not math.isfinite(ts_f) or ts_f <= 0:
            continue
        voltage = normalize_grid_voltage(item.get("voltage"))
        if voltage is None:
            continue
        entries.append({"timestamp": ts_f, "voltage": voltage})
    entries.sort(key=lambda entry: entry["timestamp"])
    return entries


def _load_voltage_history_with_status(
    data_dir: str = DATA_DIR,
) -> tuple[list[dict[str, float]], bool]:
    """Load voltage samples and report whether the source file read succeeded cleanly."""
    history_path, _ = _history_paths(data_dir)
    if not os.path.exists(history_path):
        return [], True
    try:
        with open(history_path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        logger.warning(
            "Failed to load voltage history", path=history_path, error=str(exc)
        )
        return [], False
    if not isinstance(raw, list):
        logger.warning("Invalid voltage history root type", path=history_path)
        return [], False
    return _parse_valid_entries(raw), True


def load_voltage_history(data_dir: str = DATA_DIR) -> list[dict[str, float]]:
    """Load validated, timestamp-sorted voltage samples from disk."""
    entries, _ = _load_voltage_history_with_status(data_dir)
    return entries


def record_voltage_sample(
    voltage: Any,
    timestamp: float | None = None,
    *,
    data_dir: str = DATA_DIR,
    retention_days: int = DEFAULT_VOLTAGE_RETENTION_DAYS,
) -> float | None:
    """Validate and atomically append a grid voltage reading under a file lock."""
    normalized = normalize_grid_voltage(voltage)
    if normalized is None:
        return None

    now_ts = float(timestamp) if timestamp is not None else time.time()
    if not math.isfinite(now_ts) or now_ts <= 0:
        return None

    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    history_path, lock_path = _history_paths(data_dir)
    cutoff = now_ts - (max(1, int(retention_days)) * 86400)

    with open(lock_path, "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            existing, read_ok = _load_voltage_history_with_status(data_dir)
            if not read_ok:
                return None
            entries = [entry for entry in existing if entry["timestamp"] > cutoff]
            entries.append({"timestamp": round(now_ts, 3), "voltage": normalized})
            entries.sort(key=lambda entry: entry["timestamp"])
            if not StorageUtils.save_json_sync(history_path, entries):
                return None
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)

    return normalized


async def record_voltage_sample_async(
    voltage: Any,
    timestamp: float | None = None,
    *,
    data_dir: str = DATA_DIR,
    retention_days: int = DEFAULT_VOLTAGE_RETENTION_DAYS,
) -> float | None:
    """Async wrapper for recording grid voltage without blocking the event loop."""
    return await asyncio.to_thread(
        record_voltage_sample,
        voltage,
        timestamp,
        data_dir=data_dir,
        retention_days=retention_days,
    )


def get_recent_average_voltage(
    now_ts: float | None = None,
    *,
    window_seconds: int = 600,
    min_ts: float | None = None,
    data_dir: str = DATA_DIR,
) -> tuple[float | None, int]:
    """Compute mean grid voltage over the sliding lookback window [now - window, now]."""
    ref_ts = float(now_ts) if now_ts is not None else time.time()
    lower_bound = ref_ts - max(1, int(window_seconds))
    if min_ts is not None:
        lower_bound = max(lower_bound, float(min_ts))

    values = [
        entry["voltage"]
        for entry in load_voltage_history(data_dir)
        if lower_bound <= entry["timestamp"] <= ref_ts
    ]
    if not values:
        return None, 0
    return round(sum(values) / len(values), 1), len(values)


def get_daily_voltage_summary(
    target_date: datetime.date,
    now_time: datetime.datetime | None = None,
    *,
    data_dir: str = DATA_DIR,
) -> dict[str, Any] | None:
    """Compute avg, min, max, and sample count for valid grid readings on target_date."""
    ref_now = now_time or datetime.datetime.now(KYIV_TZ)
    is_today = target_date == ref_now.date()
    max_ts = ref_now.timestamp() if is_today else None

    values: list[float] = []
    for entry in load_voltage_history(data_dir):
        ts = entry["timestamp"]
        if max_ts is not None and ts > max_ts:
            continue
        dt_entry = datetime.datetime.fromtimestamp(ts, KYIV_TZ)
        if dt_entry.date() == target_date:
            values.append(entry["voltage"])

    if not values:
        return None

    return {
        "avg_v": round(sum(values) / len(values), 1),
        "min_v": round(min(values), 1),
        "max_v": round(max(values), 1),
        "count": len(values),
    }
