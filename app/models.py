from pydantic import BaseModel, Field, RootModel, ConfigDict, field_validator
from typing import Dict, List, Literal, Optional, Any, Union
import ipaddress
import os
from urllib.parse import urlparse


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")
    timezone: str = "Europe/Kyiv"
    region: str = "kyiv"
    push_interval: int = 30
    safety_net_timeout: int = 35
    admin_chat_id: str = Field(
        default_factory=lambda: os.environ.get("ADMIN_CHAT_ID", "")
    )
    telegram_bot_token: Optional[str] = None
    telegram_channel_id: Optional[str] = None
    groups: List[str] = ["GPV36.1"]
    max_messages: int = 1
    show_intervals_detail: bool = False
    style: str = "list"
    table_format: str = "code_lines"


class Notifications(BaseModel):
    model_config = ConfigDict(extra="ignore")
    report_times: List[str] = ["06:00", "20:00"]
    mute_during_night: bool = False
    telegram_air_raid_alerts: bool = True
    telegram_daily_reports: bool = True
    telegram_weekly_reports: bool = True
    telegram_weekly_analysis: bool = True
    morning_schedule_time: str = "07:00"
    evening_schedule_time: str = "22:00"
    telegram_schedule_reminders: bool = False
    schedule_reminder_minutes: int = Field(default=15, ge=1, le=180)
    schedule_reminder_autodelete: bool = True
    schedule_reminder_night_silent: bool = True


class SourcesConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    air_quality: Dict[str, Any] = {
        "lat": "50.408",
        "lon": "30.400",
        "seb_station": "24185",
        "location_name": "Борщагівка (Симиренка)",
    }
    yasno: Dict[str, Any] = {
        "enabled": True,
        "name": "Yasno",
        "dso_id": "902",
        "region_id": "25",
    }
    github: Dict[str, Any] = {"enabled": True, "name": "ДТЕК"}
    # Air-raid alert location preset (e.g. "kyiv", "dnipro", "lviv", ..., or "off").
    air_raid: Dict[str, Any] = {"location": "kyiv"}


class AdvancedSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")
    notifications: Notifications = Notifications()
    retention: Dict[str, int] = {"event_log_days": 7, "schedule_history_days": 7}
    data_sources: Dict[str, Any] = {
        "priority": "github",
        "custom_url": "",
        "smart_deduplication": True,
        "rollover_hour": 1,
    }
    dashboard: Dict[str, bool] = {
        "show_aq": True,
        "show_radiation": True,
        "show_temp_graph": True,
        "show_charts": True,
    }
    monitoring: Dict[str, Any] = {
        "push_timeout": 35,
        "push_interval_min": 20,
        "push_interval_max": 65,
        "safety_net_delay": 5,
    }
    quiet_mode: Dict[str, Any] = {"stability_threshold_h": 24, "auto_confirm": True}


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    settings: AppSettings = AppSettings()
    sources: SourcesConfig = SourcesConfig()
    advanced: AdvancedSettings = AdvancedSettings()
    ui: Dict[str, Any] = {}


class AppState(BaseModel):
    model_config = ConfigDict(extra="ignore")
    status: str = "unknown"
    last_seen: float = 0.0
    went_down_at: float = 0.0
    came_up_at: float = 0.0
    secret_key: Optional[str] = None
    alert_status: str = "clear"
    alert_type: str = "clear"
    alert_types: List[str] = Field(default_factory=list)
    alert_city: bool = False
    alert_region: bool = False
    quiet_mode: str = "auto"
    quiet_status: str = "active"
    pending_confirmation: bool = False
    safety_net_pending: bool = False
    safety_net_sent_at: float = 0.0
    safety_net_triggered_for: float = 0.0
    muted_until: float = 0.0
    stability_start: float = 0.0
    admin_token: Optional[str] = None
    last_schedule_hash: Optional[str] = None
    alert_start_time: Optional[float] = None
    alert_start_times: Dict[str, float] = Field(default_factory=dict)
    # Alert location preset the stored alert state belongs to (None = legacy Kyiv).
    alert_location: Optional[str] = None
    schedule_reminders_sent: Dict[str, float] = Field(default_factory=dict)
    schedule_reminder_messages: List[Dict[str, Any]] = Field(default_factory=list)
    pwa_schedule_reminders_sent: Dict[str, float] = Field(default_factory=dict)


class ScheduleDay(BaseModel):
    model_config = ConfigDict(extra="ignore")
    status: str = "unknown"
    slots: Optional[List[Union[bool, None]]] = None


class ScheduleGroup(RootModel):
    root: Dict[str, ScheduleDay]


class SchedulesData(BaseModel):
    model_config = ConfigDict(extra="ignore")
    yasno: Optional[Dict[str, Dict[str, ScheduleDay]]] = None
    github: Optional[Dict[str, Dict[str, ScheduleDay]]] = None


def _validate_push_endpoint(value: str) -> str:
    cleaned = value.strip()
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise ValueError("Push endpoint must be a valid HTTPS URL")
    if host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("Push endpoint host is not allowed")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
    ):
        raise ValueError("Push endpoint IP is not allowed")
    return cleaned


class SubscribeRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    endpoint: str = Field(..., min_length=5, max_length=2048)
    keys: dict = Field(...)
    expirationTime: Optional[Any] = None

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, v: str) -> str:
        return _validate_push_endpoint(v)


class PushPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    schedule_reminders: bool = False
    reminder_minutes: int = Field(default=15, ge=1, le=180)
    night_policy: Literal["silent", "off", "always"] = "silent"


class PushSubscribePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    subscription: SubscribeRequest
    prefs: Optional[PushPreferences] = None


class PushPreferencesUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    endpoint: str = Field(..., min_length=5, max_length=2048)
    prefs: PushPreferences

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, v: str) -> str:
        return _validate_push_endpoint(v)


class PushUnsubscribeRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    endpoint: str = Field(..., min_length=5, max_length=2048)


class OutageActionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    action: str = Field(pattern=r"^(confirm|ignore)$")
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,64}$")


class AdminConfigRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    settings: AppSettings = Field(default_factory=AppSettings)
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    advanced: AdvancedSettings = Field(default_factory=AdvancedSettings)
    ui: Dict[str, Any] = Field(default_factory=dict)
    config: Optional[AppConfig] = None

    def get_app_config(self) -> AppConfig:
        if self.config is not None:
            return self.config
        return AppConfig(
            settings=self.settings,
            sources=self.sources,
            advanced=self.advanced,
            ui=self.ui,
        )


class QuietModeRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    mode: str = Field(pattern=r"^(auto|forced_on|forced_off)$")
    unmute: bool = False


class SafetyNetReactRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    action: str = Field(pattern=r"^(confirm|ignore|dontknow|down|tech)$")
    value: Optional[int] = Field(default=30, ge=1, le=1440)


class LogAddRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    event: str = Field(pattern=r"^(up|down)$")
    timestamp: Optional[float] = None


class RestoreBackupRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    filename: str = Field(pattern=r"^(backup_[\w-]+\.json|pre_restore)$")


class ManualDownRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,64}$")
