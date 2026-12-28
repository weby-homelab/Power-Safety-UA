# Release v3.11.0

**Schedule Reminders (Telegram + PWA), 21:00–07:00 Silent Night Mode & 24/7 Night-Shift Mode (#252)**

Special thanks to **@maxindahouze** for contributing PR #252 (schedule reminders with auto-delete and isolated worker loop)!

## What's New & Fixed
- **Telegram Schedule Reminders (`app/schedule_reminders.py`, `app/run_background.py`, `templates/admin.html`):**
  - Opt-in (`telegram_schedule_reminders: false` by default) reminders N minutes (1–180, default 15) before scheduled outages and power returns, displaying block interval and duration (or `з HH:MM` when tomorrow's schedule is unknown).
  - Runs in an isolated `schedule_reminders_loop()` every 30 s so Telegram delays never block `schedule_loop`.
  - Automatically skips `emergency` schedules, active Quiet Mode (`forced_on` and `quiet_status == "quiet"`), and transitions where power is already in the target state.
  - Auto-deletes reminder messages once the event starts or power switches early (`schedule_reminder_autodelete: true`), stopping immediately on permanent Telegram 4xx delete errors (`app/telegram_client.py`).
  - **Silent Night Mode (21:00–07:00 `Europe/Kyiv`):** New `schedule_reminder_night_silent` option (default `true`) sends channel reminders silently at night to prevent waking subscribers.
  - Hardening: safe `.replace("{minutes}", ...)` substitution for custom `ui.text`, spring-DST negative duration clamp, `_unsaved["sent"]` dedup race guard, `state_save_errors` metric increment, admin tooltip note for delete rights, and `0` min clamping fix.
- **Personal PWA Schedule Reminders & 24/7 Night-Shift Mode (`app/push_service.py`, `app/main.py`, `static/service-worker.js`, `templates/index.html`):**
  - Per-device notification settings modal (`⚙️` button in PWA header, full UA/EN translations, visible toast feedback) synced via `POST /api/push/preferences`.
  - Independent of Telegram channel settings and Telegram Quiet Mode — each user chooses their own opt-in toggle, lead time (`5 / 10 / 15 / 30 / 60` min), and night policy for **21:00–07:00**:
    - `silent`: quiet push with no sound or vibration;
    - `off`: skip schedule reminders overnight;
    - `always`: **on-duty 24/7 mode** with sound and vibration even during Telegram channel Quiet Mode.
  - Service Worker (`CACHE_NAME = power-safety-v3.11.0`) respects `silent` strictly (no `vibrate`, `renotify: false`).
- **Security & Reliability (`app/models.py`, `app/push_service.py`):**
  - Pydantic HTTPS + SSRF/private/loopback endpoint validation on push subscribe & preferences APIs.
  - `fcntl.flock` locking and atomic `0600` writes for `push_subscriptions.json`, hashed endpoint deduplication in `AppState.pwa_schedule_reminders_sent`, and automatic cleanup of expired `404/410` subscriptions.
- **Tests:** Added `tests/test_pwa_schedule_reminders.py` and expanded `tests/test_schedule_reminders.py`.

---

# Release v3.10.0

**Multi-City Ukraine Support, Disable Air-Raid Alerts Mode, City Presets & Retry-Safe Reconciliation (#232, #242, #246)**

Special thanks to **@maxindahouze** for contributing PR #242 (configurable air-raid alert location and Dnipro support) and opening Issue #232!

## What's New & Fixed
- **25 Ukrainian Cities & Regions (`app/locations.py`, `app/light_service.py`):**
  - Kyiv (strict isolation from Kyiv Oblast preserved), Kyiv Oblast, Dnipro, Kryvyi Rih, Kharkiv, Odesa, Lviv, Zaporizhzhia, Mykolaiv, Vinnytsia, Poltava, Kremenchuk, Chernihiv, Sumy, Cherkasy, Zhytomyr, Khmelnytskyi, Rivne, Lutsk, Ivano-Frankivsk, Ternopil, Chernivtsi, Uzhhorod, Kropyvnytskyi, and Kherson.
  - Verified against live `alerts.in.ua` v3 (`luid`, `lruid`, `loi`), JAAM, and Ubilling feeds.
  - Dedicated JAAM city keys recognized for Kharkiv & Zaporizhzhia; missing legacy city coverage returns `unknown` instead of a false all-clear.
- **Disable Air-Raid Alerts (`off`):** Set `sources.air_raid.location: "off"` (or `enabled: false` / aliases `disabled`, `none`) to skip all alert API polling, close open intervals silently, and hide `#alert-card` and `#alert-map-card` on the dashboard (#232).
- **Admin UI Presets & Schedule Controls (`templates/admin.html`, `app/main.py`):**
  - Dynamic city dropdown (+ `off`), GitHub/Yasno enable toggles, Yasno operator selector (`25:902` Kyiv DTEK, `3:301` Dnipro DnEM, `3:303` Dnipro CEK, or custom IDs), `<datalist>` for `outage-data-ua` regions (`kyiv`, `kyiv-region`, `dnipro`, `odesa`, `poltava`), and a one-click **«Застосувати пресет міста»** button.
  - Invalidates `_api_status_cache` immediately on `POST /api/admin/config`.
- **Retry-Safe Location Switch & Exactly-Once Recovery (`app/light_service.py`):** Tagged history entries with `location`, derived `stored_location` from persisted `latest_state`, rolled back in-memory `state` on `save_state()` failure, and delivered start notifications exactly-once upon recovery.
- **Non-Kyiv Reliability Fixes (`app/parser_service.py`, `app/reports/daily.py`):** Skips empty/invalid GitHub regions cleanly without HTTP errors and reads `sources.air_quality` for Open-Meteo AQI fallback in daily reports.
- **Docs & Tests:** Updated `docs_site/configuration.md` and `docs_site/faq.md`; added regression coverage in `tests/test_air_raid_alerts.py` and `tests/test_parser.py` (`341 passed`, 60.81% coverage, `app/locations.py` 100%).

---

# Release v3.9.41

**Schedule Source Migration, Empty Preset Fix, Midnight Flapping Suppression & Sync Metric Fix (#243, #244)**

## What's New & Fixed
- **Repository Migration (`app/parser_service.py`):** Updated `GITHUB_URL` from `Baskerville42/outage-data-ua` to `uapowerguardkit/outage-data-ua` following the upstream organization move.
- **Empty Weekly Preset Handling (`app/parser_service.py`):** Added `_preset_has_outages()` so groups whose weekly preset contains only `'yes'` slots (all 60 active Kyiv groups `GPV1.1`–`GPV60.1`) report `{"slots": None, "status": "pending"}` for dates absent from `fact` instead of false 24/7-ON schedules, while keeping preset fallback intact for regions with real weekly templates (e.g., `kyiv-region`).
- **Midnight Rollover Flapping Suppression (`app/parser_service.py`):** Updated `has_schedule_changed()` to ignore newly added dates that are `pending` or contain no outage slots while still detecting real slot edits, newly added outages, and `emergency` transitions.
- **Accurate Current/Future History (`app/parser_service.py`):** Updated `update_local_schedules()` to preserve past dates (`date < today`) in `schedule_history.json` and refresh `date >= today` from the configured priority source so cancelled or shifted outage slots no longer stick permanently.
- **Text Report Source Priority (`app/reports/text.py`):** Added `get_source_priority(cfg)` and replaced hardcoded `['github', 'yasno']` loops so text reports follow `advanced.data_sources.priority`.
- **Local Sync Metric Fix (`app/light_service.py`):** Captured local `update_local_schedules()` success status in `sync_schedules()` so `schedule_syncs_total{status="success"}` increments accurately.
- **Tests:** Added regression tests in `tests/test_parser.py` and `tests/test_text_report.py` (`314 passed`, 59.98% coverage).

---

# Release v3.9.40

**Human-Friendly Voltage Status Labels in Telegram Notifications (#239, #240)**

## What's New & Fixed
- **DSTU EN 50160 Voltage Classification (`app/voltage_service.py`):** Added `round_voltage_value`, `get_voltage_status`, `format_voltage_status_line`, and `get_daily_voltage_status` classifying whole-volt rounded readings into:
  - `207–253 В`: `✅ Напруга в нормі: 220 В`
  - `170–206 В`: `⚠️ Напруга нижче норми: 170 В`
  - `254–265 В`: `⚠️ Напруга вище норми: 265 В`
  - `<170 В` / `>265 В`: `✴️ Напруга критична: 105 В` / `292 В`
- **Public Telegram Notifications (`app/light_service.py` & `app/reports/daily.py`):** Applied human-friendly status labels to `🟢 Світло з'явилося` recovery messages, 10-minute live `📊 Моніторинг` captions (`(10 хв)`), and finalized `📊 Підсумковий звіт` daily summaries (including `⚠️ Напруга нестабільна` when a day spans both below and above normal limits).
- **Config Migration (`app/config_runtime.py`):** Cleared exact legacy default voltage templates (`avg_voltage_up` / `live_voltage_up`) so existing deployments automatically adopt dynamic status lines while keeping custom templates intact (now with `{icon}` and `{status}` placeholders).
- **Tests:** Updated and expanded `tests/test_voltage_reporting.py` and `tests/test_config_icon_migration.py` (`306 passed`, 57.32% coverage).

---

# Release v3.9.39

**Whole-Volt Telemetry Formatting & Unified Light-Up Voltage Label (#236, #237)**

## What's New & Fixed
- **Whole-Volt Display (`app/voltage_service.py`):** Rounded `format_voltage_value` output to the nearest whole volt (`ROUND_HALF_UP`), so live monitoring (`⚡ Напруга (10 хв): ~215 В`), outage daily fallback, light restoration (`⚡ Напруга в мережі: 216 В`), and daily summaries (`сер. / мін. / макс.`) render cleanly without decimals while preserving 0.1 V precision in `voltage_history.json`.
- **Unified Light Restoration Label (`app/light_service.py` & `app/config_runtime.py`):** Standardized `🟢 Світло з'явилося` notifications to `⚡ Напруга в мережі: {voltage} В` for both stabilization average (`avg_voltage`) and single live readings (`voltage`), and added automatic migration of exact legacy defaults (`avg_voltage_up` / `live_voltage_up`) while keeping custom text untouched.
- **Tests:** Updated and expanded `tests/test_voltage_reporting.py` and `tests/test_config_icon_migration.py` (`279 passed`, 57.04% coverage).

---

# Release v3.9.38

**Grid Voltage Telemetry, Light-Up Recovery Voltage & Daily Voltage Reporting (#233, #234)**

## What's New & Fixed
- **Grid Voltage Telemetry Ingestion:** Extended `GET /api/push/{key}` (and `/api/ping/{key}`) with optional `voltage` and `avg_voltage` query parameters validated strictly within `[50.0, 350.0]` V. Malformed or out-of-range parameters never fail heartbeat processing.
- **Resilient Atomic Voltage History (`app/voltage_service.py`):** Persists readings into `voltage_history.json` under `fcntl.flock` with atomic `0600` replacement, 14-day retention pruning, strict read-failure protection (preserving existing history if disk reads fail), and isolated error handling inside `push_api`.
- **Light Restoration Notifications (`app/light_service.py`):** Displays `⚡ Середня напруга: ... В` in `🟢 Світло з'явилося` messages when stabilization average voltage is supplied (and `⚡ Напруга мережі: ... В` when only a single live reading is provided).
- **10-Minute Live Monitoring & Daily Summary (`app/reports/daily.py`):** Displays rolling 10-minute average grid voltage (`⚡ Напруга (10 хв): ~... В`, or outage fallback) in `📊 Моніторинг за DD.MM.YYYY` captions using unfloored evaluation timestamps, and summarizes daily grid voltage (`сер. ... В / мін. ... В / макс. ... В`) in finalized daily reports (`📊 Підсумковий звіт за DD.MM.YYYY`).
- **Tests:** Added regression suite in `tests/test_voltage_reporting.py` covering validation, retention pruning, storage error isolation, recovery labels, unfloored rolling windows, and daily report summaries (`277 passed`).

---

# Release v3.9.37

**Eliminate Duplicate Weekly Reports, Expand Telegram Upload Timeout & Enforce Atomic Replacement (#215)**

## What's New & Fixed
- **Expanded Telegram Photo Upload Timeout:** In `app/telegram_client.py`, configured dedicated `PHOTO_UPLOAD_TIMEOUT = (15, 75)` (15s connect, 75s read) for multipart photo upload endpoints (`sendPhoto` and `editMessageMedia`). This accounts for Telegram API server-side image processing and ingestion spikes during peak reporting hours (e.g. 00:15–00:25), eliminating premature socket read timeouts.
- **Dynamic Max Total Retry Calculation:** Replaced hardcoded 25.0s retry budget in `TelegramClient._make_request` with dynamic calculation scaled to request timeout.
- **Prevented Duplicate Sends on Upload ReadTimeout:** Explicitly caught `requests.exceptions.ReadTimeout` during file uploads in `_make_request` to immediately abort blind retries, preventing duplicate photo dispatch when the server has already received the payload.
- **Weekly Report Deduplication & Atomic Replacement:** In `app/reports/weekly.py`, enforced `is_weekly_delivered` check to skip dispatch if the target period is already marked delivered (overrideable with `--force-send`). If a report is re-sent or retried, any superseded message ID for the target period is cleanly deleted via `client.delete_message(last_id)`.
- **Scheduler Retry Dampening:** In `app/light_service.py`, enforced worker session flag check (`weekly_sent_date != today_date`) and a 180-second cooldown between weekly retry attempts, eliminating rapid-fire retries every minute.
- **Unit Test Coverage:** Added unit test suite in `tests/test_report_delivery_hotfix.py` (tests 31–35) validating weekly deduplication, force-send override, atomic superseded deletion, extended upload timeout, and upload read timeout retry suppression.

---

# Release v3.9.36

**Eliminate Midnight Duplicate Graphic Reports & Resilient Photo Updates (#213)**

## What's New & Fixed
- **Eliminated Midnight Duplicate Graphic Reports:** Deferred initial Telegram graphic report creation during night hours (00:00 - 06:00) when power is normal (`t_down == 0`). This prevents duplicate graphic messages from being posted at 00:10 immediately after yesterday's 00:01 final summary (#213). Initial Telegram daily report creation now begins at morning schedule time (06:00) or immediately if an outage occurs at night.
- **Prevented False-Fallback Duplicates on Transient Telegram Errors:** In `app/reports/daily.py`, updated `update_telegram_photo` to return the resulting message ID, and stopped blindly invoking `send_telegram_photo` when `editMessageMedia` encounters transient server errors (5xx) or network timeouts. Fallback message creation only occurs when the message is genuinely uneditable/deleted, updating `daily_report_id.json` with the new message ID.
- **Unit Test Coverage:** Added unit test suite in `tests/test_report_delivery_hotfix.py` covering night deferral, night outage exception, and transient edit failure fallback prevention.

---

# Release v3.9.35

**Streamlined Live Rolling Daily Caption & Enriched Final Daily Summary (#211)**

## What's New & Fixed
- **Streamlined Live Rolling Daily Caption:** Redesigned the 10-minute rolling Telegram daily report caption to eliminate visual noise and cognitive dissonance. The live caption displays concise operational metrics: elapsed power hours (`💡 Світло було`, `⚡ Світла не було`), real-time schedule compliance (`⚖️ Графік: виконується (+X хв)`), an active alert banner if an air raid alert is currently underway, and current air quality index (`🌫️ Повітря зараз: {label} (AQI {val})`).
- **Eliminated Daytime Statistical Noise:** Removed confusing 24h-normalized percentages, inactive zero-duration air raid levels (`Червоний 0 хв (0.0%)`), and confusing whole-day plan vs mid-day fact discrepancies from live rolling captions.
- **Enriched Final Daily Summary:** Retained and refined comprehensive 24-hour analytical breakdown for final archived reports (dispatched at 00:01 for the past day) including full percentage distributions, complete air raid alert levels, and 24h AQI breakdown.
- **Unit Test Coverage:** Updated and added tests in `test_daily_report.py` and `test_v3_9_26_minimal_semantic_icons.py` verifying both live rolling and final report layouts.

---

# Release v3.9.34

**Dedicated Worker Heartbeat & Container Healthcheck Reliability (#202)**

## What's New & Fixed
- **Dedicated Worker Heartbeat:** Implemented `WORKER_HEARTBEAT_FILE` in `app/light_service.py` touched upon worker startup and on each `_monitor_loop_iteration()` (throttled to 15 seconds) to reliably reflect background worker event loop liveness.
- **Worker Healthcheck Correction:** Updated `docker-compose.yml` healthcheck for `background-worker` to verify `worker_heartbeat` freshness (< 120s) instead of `power_monitor_state.json`. This completely eliminates false-positive `unhealthy` container states during prolonged periods of steady power or blackouts when no state transitions occur.
- **Unit Test Coverage:** Added unit test suite `test_worker_heartbeat.py` covering heartbeat creation, throttling, and write exception resilience.

---

# Release v3.9.33

**Security & Dependency Refresh (43 Dependabot Alerts Resolved, OpenTelemetry Sync, Core Dependencies)**

## What's New & Fixed
- **43 Dependabot Alerts Resolved:** Upgraded `pillow` to `13.0.0` to resolve 41 vulnerabilities (including Critical/High heap buffer overflows, use-after-free, and DoS), pinned `certifi==2026.10.23` in accordance with TLS Security Policy, and updated `opentelemetry-api` to `1.45.1` addressing unbounded tracestate parsing DoS.
- **OpenTelemetry Lockstep Synchronization:** Synchronized `opentelemetry-api`, `opentelemetry-sdk`, and `opentelemetry-exporter-otlp-proto-http` to version `1.45.1`, and instrumentations (`fastapi`, `requests`) to `0.66b1`, fixing dependency resolution conflicts present in isolated bumps.
- **Dependency Upgrades:** Bumped `python-dotenv` to `1.2.4`, `starlette` to `1.7.0`, and `responses` to `0.26.3`.

---

# Release v3.9.32

**Scheduled Telegram Outage Schedules (07:00 Morning & 22:00 Next-Day Evening)**

## What's New & Fixed
- **Morning Outage Schedule at 07:00:** The morning text schedule report is now dispatched at 07:00 (suppressing nocturnal posts before 07:00), providing the current day's outage intervals when users wake up.
- **Dedicated Evening Schedule at 22:00:** The evening schedule report is now dispatched at 22:00 and focuses exclusively on tomorrow's schedule without repeating the morning day's schedule ("без раннішнього").
- **Configurable Notification Windows:** Added `morning_schedule_time` (default `"07:00"`) and `evening_schedule_time` (default `"22:00"`) configuration options under `advanced.notifications`.
- **Target Day Holiday Independence:** Updated holiday report checks so an all-on status today does not suppress tomorrow's schedule during the evening slot.

---

# Release v3.9.31

**Live Air Raid Alert Levels (Yellow & Red) Correction & JAAM Fallback Preservation**

## What's New & Fixed
- **Official Live Feed:** Switched default typed alert feed from stale `v3/etryvoga` endpoint to live `https://api.alerts.in.ua/v3/alerts/active.json`.
- **Yellow Alert Level Preservation:** Prevented JAAM binary siren checks from overwriting explicit Yellow alert levels with Red.
- **Alerts.in.ua v3 Compact Format:** Full support for compact records (`al: 1` for Yellow, active records defaulting to Red sirens).

---

# Release v3.9.30

**Enhanced Telegram Power Events, Daily AQI/Alert Breakdown & Localized Weekly Reports**

## What's New & Fixed
- **Power Event Grammar:** Clear semantic notifications on outage and restoration with exact deviation, duration, and scheduled intervals.
- **Daily Report Breakdown:** Added Yellow/Red air raid alert statistics and Air Quality Index (AQI) duration with % of day.
- **Weekly Report Analysis & Bug Fixes:** Fixed `-0 хв` deviation bug, standardized hours & minutes, added `telegram_weekly_analysis` toggle, and localized verdict text.

---

# Release v3.9.29

**Cross-Source Tomorrow Schedule Fallback & Accurate Outage Status**

## What's New & Fixed
- Added a cross-source fallback for tomorrow's schedule when the preferred source is pending or unavailable.
- When power is on and no outages remain today, the dashboard now reports "No outages scheduled" instead of "Schedule unknown".

---

# Release v3.9.28

**Transient UAV Alert Expiration & Finished State Filter**

## What's New & Fixed
- Filtered finished records from the typed air-raid feed.
- Added a 20-minute TTL for transient UAV warnings while retaining the 12-hour TTL for explicit official alerts.
- Added JAAM cross-checking so an active red siren takes precedence over non-red statuses.

---

# Release v3.9.27

**Quiet Mode Air Raid Alert Suppression & Admin Config Save Fix**

## What's New & Fixed
- **Complete Quiet Mode Suppression:** Suppressed all Telegram air raid alerts and reactive outage messages when Quiet Mode is active (`quiet_status == "quiet"` or `quiet_mode == "forced_on"`), ensuring silence in group chats during stable operation.
- **Admin Config Save Resiliency:** Fixed HTTP 422 validation errors when saving configuration in `/admin` by supporting both flat and nested JSON payloads in `AdminConfigRequest` schema (`get_app_config()`).
- **Secret Sanitization:** Protected existing bot tokens from being overwritten by masked placeholder values (`*` / `...`) when saving admin configuration.

---

# Release v3.9.26

**Minimal Semantic Icons**

## What's New
- **Unified Semantic Symbols:** Standardized semantic icons across dashboard and Telegram notifications (`💡` light on, `⚡️` light off, `🟡` warning, `🔴` critical, `🟢` clear).
- **Runtime Migration:** Automatic migration from legacy symbols to new semantic defaults with backward-compatibility for user custom icons.

---

# Release v3.9.25

**Dedicated Admin Auth Card & Security Hygiene**

## What's New & Fixed
- **Dedicated Auth Card:** Clean mobile-first Glassmorphism login card with password visibility toggle and inline error recovery.
- **Header-Based Auth:** Admin authentication standardized on `X-Admin-Token` and `Authorization: Bearer <token>` headers; tokens stored strictly in `sessionStorage`.
- **Secret & URL Hygiene:** Scrubbed query parameters (`?t=`, `#t=`) via `history.replaceState`; purged raw tokens from console startup logs (displaying only sha256 fingerprints) and `/api/admin/data` responses.

---

# Release v3.9.24

**Reliability, Delivery Persistence & Granular Alert Tracking**

## What's New & Fixed
- **Delivery Transaction Gate:** File-locked delivery persistence (`report_delivery_state.json`) prevents duplicate report sends across worker restarts.
- **Granular Threat Timing:** Independent start timestamps per alert level (`alert_start_times`) and multi-threat clear notifications.
- **Startup Reconciliation:** 180-second safety window on startup suppresses false outage/restoration alerts caused by service reboots.

---

# Release v3.9.23

**Supply-Chain Hardening, SBOM & Immutable Digest Pinning**

## What's New
- **CI Security Gate:** Trivy PR image candidate scanning with strict blocking gate on HIGH/CRITICAL CVEs.
- **SLSA & SBOM:** Release generation and publication of SPDX JSON SBOM and immutable digest verification.
- **Compose Parameterization:** Parameterized `docker-compose.yml` with `POWER_SAFETY_IMAGE` variable for deterministic image pinning.

---

# Release v3.9.22

**Telegram Graphic Report Delivery Hotfix**

## What's New & Fixed
- **Scheduled Report Delivery in Quiet Mode:** Restored delivery of scheduled final daily and weekly graphic summaries while in Quiet Mode via `telegram_daily_reports` and `telegram_weekly_reports`.
- **Transactional Telegram Transport:** Bounded retries, 429 rate limit backoff, and safe error logging without credential leakage.

---

# Release v3.9.21

**Event & State Visual Identity**

## What's New
- Unified semantic visual tokens across daily and weekly reports, the live dashboard, and Telegram messages.
- Solid Fact bars distinguish measured power states; indigo hatch identifies planned outages; clear alerts use a quiet dotted track.
- Unknown power, schedule, alert, and AQI states are explicit and non-ambiguous instead of borrowing confirmed-state colors.
- Warning and critical alert levels retain amber/red identity, while AQI uses a thinner environmental strip.
- UA/EN and dark/light report variants keep their existing filenames and the dashboard image contract.

## Compatibility
- No storage schema, alert classification, Kyiv isolation, source URL, authentication, CSP, retention, or notification-routing changes are included.
- Legacy report statistics and Telegram icon overrides remain supported.

---

# Release v3.9.18

**Fix Stale Ghost Air Raid Alerts, JAAM Key Compatibility & Alert Cross-Validation**

## What's Fixed
- **Stale Ghost Alerts Elimination:** Fixed persistent phantom air raid alert in Kyiv caused by orphaned records (> 42 hours old) in third-party typed feed (`v3/etryvoga/alerts/active.json`) by adding strict max-age filtering (`age > 12h`) in `parse_typed_alerts`.
- **JAAM Kyiv Key Compatibility:** Fixed `parse_alert_states` to accept both `"Київ"` and `"м. Київ"`, enabling full compatibility with the fast JAAM alert map API for the capital.
- **Fast Official Cross-Check:** Added rapid verification with JAAM when the typed scraper reports clear, ensuring official DSNS/AFU alerts are never missed.
- **Anomalous Alert Duration Sanitization:** Prevented Telegram notifications from announcing absurdly long alert durations (> 12 hours) when recovering from stale/orphaned alert states.
- **Configurable Endpoints:** Made `ALERTS_API_URL`, `TYPED_ALERTS_API_URL`, and `JAAM_ALERTS_API_URL` configurable via environment variables.

---

# Release v3.9.17

**UI Bell Notification & Language Switcher Fixes, Service Worker Hardening**

## What's Fixed
- **Notification Bell UI (`🔕` ➔ `🔔`):** Fixed Service Worker installation failure caused by missing `/static/dashboard_preview.jpg` in cache assets, which caused `navigator.serviceWorker.ready` to hang indefinitely and prevented notification bell UI (`🔕` ➔ `🔔`) from updating.
- **Immediate UI Responsiveness:** The notification toggle button now updates its icon and state immediately upon permission grant without waiting for background Web Push handshake.
- **Next-Language Toggle Display:** The language toggle button now clearly displays the next target language (`EN` when viewing in Ukrainian, `UA` when viewing in English) with localized tooltips.
- **Resilient Asset Caching:** Individual caching errors in Service Worker no longer block worker installation.

---

# Release v3.9.16

**Reliable fallback alert resolution and accurate downgrade transitions**

## What's Fixed
- Fallback APIs (JAAM and Ubilling) correctly propagate "clear" alert status instead of masking it as unknown, guaranteeing reliable alert cancellation when primary Alerts.in.ua is unreachable.
- Alert downgrade from Red to Yellow in Telegram notifications sends an all-clear notification for the red threat in Ukrainian (`ВІДБІЙ ТРИВОГИ (червоний рівень)`) while notifying that the yellow warning level remains.
- Fallback chain is invoked when typed alert payload fails schema validation instead of returning None.
- Stale alert start timestamps are reset on all-clear to avoid duration inflation.

---

# Release v3.9.15

**Render immediate danger above warning level**

## What's Fixed
- Yellow intervals are rendered first and red intervals last.
- When levels overlap, the chart now visibly matches the red live dashboard card.

---

# Release v3.9.14

**Self-heal incomplete typed alert history**

## What's Fixed
- Reconciles live yellow/red levels with explicit history on every valid alert snapshot.
- Repairs a missing red active/clear event without sending a duplicate Telegram notification.
- Refreshes daily and weekly reports after the repair, keeping chart bars aligned with the dashboard card.

---

# Release v3.9.13

**Keep live red alert level synchronized with report history**

## What's Fixed
- Legacy untyped alert events no longer suppress a new explicit red transition.
- Daily/weekly report history now records the same typed red state shown by the live dashboard card.
- Existing legacy history remains readable as the documented fallback.

---

# Release v3.9.12

**Restore full-width alert strips**

## What's Fixed
- Daily and weekly alert intervals now use the complete alert-strip height and width.
- Removed the artificial yellow/red internal lanes and their visible separation gap.
- Red intervals remain the later overlay when yellow and red levels overlap in time.

---

# Release v3.9.11

**Typed air-raid levels in dashboard, reports, and Telegram**

## What's New
- Reads validated yellow warning-level and red immediate-danger records from Alerts.in.ua.
- Shows the effective level and location in the dashboard alert card; red takes precedence when both levels are active.
- Renders yellow/red intervals and legends in daily and weekly charts.
- Includes the level in immediate alert/clear Telegram messages, daily report captions, and the weekly Telegram summary.
- Keeps legacy `air_raid_log.json` records compatible as red official-alert intervals.

---

# Release v3.9.4

**Dashboard layout fix (CSP regression)**

## What's Fixed
- The dashboard layout broke in v3.9.1–v3.9.3 because the Content-Security-Policy `style-src`/`script-src`
  carried a per-request `nonce`. Per the CSP spec, when a nonce is present `'unsafe-inline'` is ignored,
  so every inline `style="..."` attribute and JS-applied style was blocked by the browser.
- Symptoms: tiny AQI number, unstyled AQI/temp/hum grid items, wrong air-raid map sizing, broken mini-graphs.
- Fix: dropped the nonce from `style-src`/`script-src` (kept `'unsafe-inline'`), so inline styles/JS are
  allowed again — the dashboard now renders identically to v3.9.0.
- Added `media-src` so the Web Push "ding" sound is permitted.

### 🐳 Docker
- Image rebuilt and published as `webyhomelab/power-safety-ua:3.9.4` (and `:3.9`, `:latest`).

# Release v3.9.0

**Performance, Reliability & Observability Improvements**

## What's New:

### 📊 Centralized Metrics (app/metrics.py)
- HTTP request duration & counters (power_http_requests_total, power_http_request_duration_seconds)
- Loop health gauge + restart counters (power_loop_health, power_loop_restarts_total)
- Telegram message/error counters (power_telegram_messages_total, power_telegram_errors_total)
- Schedule sync & air raid alert counters (power_schedule_syncs_total, power_air_raid_alerts_total)
- Metadata info gauge (version, role)

### 🔄 Exponential Backoff for All Background Loops
- monitor_loop, alerts_loop, schedule_loop, metrics_collector_loop
- Exponential backoff to 300s max on failure
- loop_health gauge: 1=healthy, 0=down/restarting
- Graceful shutdown via SIGTERM/SIGINT handlers (both API and worker containers)

### 🗄️ SQLite WAL Mode (app/db.py)
- PRAGMA journal_mode=WAL — better concurrent performance
- PRAGMA synchronous=NORMAL — balance of speed and durability
- PRAGMA busy_timeout=5000 — 5s timeout for locked DB
- vacuum_db() support for periodic maintenance
- event_log_errors Prometheus counter

### 🐳 Docker Improvements
- Worker healthcheck: checks power_safety.db file existence
- stop_grace_period: 30s for both containers (graceful shutdown)
- Removed pids_limit (conflict with Docker Compose v2.40.3)
- Added localhost:5050 to default ALLOWED_ORIGINS

### 🕸️ HTTP Request Duration Middleware
- All API endpoints now auto-measured for duration

### 🧪 18 New Tests (total: 107)
- CircuitBreaker, ScheduleChangeDetection, SSRFBlocklist
- LoopBackoff, HealthEndpoints with new metrics

### 📊 Stats
- Files changed: 11 (4 new, 7 modified)
- Lines added: 541, removed: 216
- Tests: 107/108 passing (1 pre-existing mock scope issue)
- Ruff: clean, Bandit: 0 new issues

---

# Release v3.8.0

**Comprehensive Security, Architecture & PWA Improvements**

## What's New:

### 🔒 Security Fixes (C1-C7)
- **C1:** Fix SafetyNetReactRequest regex to accept `down`/`tech` actions (safety-net UI was broken)
- **C2:** Redact `secret_key` and `admin_token` from admin API response (were leaking secrets)
- **C3:** Add file lock for `event_log.json` writes in concurrent container scenario
- **C4:** Migrate 6 blocking TelegramClient calls in webhook to async `_async_telegram_post`
- **C5:** Wrap `get_air_raid_alert()` in `asyncio.to_thread()` in alerts loop
- **C6:** Make `admin_service_restart` Docker-aware
- **C7:** Unify version across all sources

### 🏗️ Architecture Refactoring
- Replace ~97 `print()` calls with structlog across 7 files
- Add `ThreadPoolExecutor(max_workers=4)` replacing 12 `threading.Thread` spawns
- Remove stale module-level credential snapshots, add lazy getters

### 🐳 CI/CD Hardening
- Add Python 3.13 matrix, bump coverage threshold 30→50
- Add paths-ignore, Trivy image scan, requirements-dev.txt
- Add anyio thread limiter config (100 threads)

### 🎨 PWA & A11y
- Remove `user-scalable=no` from viewport (WCAG compliance)
- Add `<noscript>` fallback, GZipMiddleware
- Fix manifest.json, add Cache-Control headers
- Add `/api/version` endpoint, `notificationclose` listener

### 📚 Documentation
- Add `CHANGELOG.md`, `SECURITY.md`, `CODEOWNERS`

### 📊 Stats
- Total changes: 5 PRs (#109, #111, #113, #116, #118)
- Files changed: 19
- Tests: 90/90 passing (was 85)
- Ruff: clean, Bandit: 0 issues

---

# Release v3.7.3

**Admin Panel Fix — Query Token Access Restored**

## What's New:
- Fix: restored `?t=` query-param support in `/admin` and `check_admin_token` (broken in v3.7.1)
- Migrated admin.html all API calls from `?t=${token}` to `X-Admin-Token` header for security
- Updated `telegram_bot_token_masked` reference in admin UI
- Added missing `Query` import

---

# Release v3.7.2

**CI Fixes & Dependency Updates**

## What's New:
- Fix CI: `tzdata==2026a` → `2026.2` (PyPI compatibility)
- Fix CI: synced `ruff==0.15.20` across local/CI (version mismatch caused format drift)
- Fix CI: restored `B404/B603/B607` bandit skips (safe subprocess usage)
- Bump: fastapi 0.135.3→0.139.0
- Bump: numpy 2.1.3→2.5.1
- Bump: uvicorn 0.34.0→0.50.2
- Bump: pydantic 2.13.0→2.13.4
- Bump: slowapi 0.1.1→0.1.10
- Bump: GitHub actions (checkout@v7, setup-python@v6, codeql-action@v4)
- Cleanup: 10 stale Dependabot branches removed

---

# Release v3.7.1

**Security Hardening, Rate Limiting, Supply-Chain Security & Refactoring**

## Что нового / What's New:

### 🔒 Security (Critical Fixes)
- **Webhook Secret Validation:** Telegram webhook now validates `X-Telegram-Bot-Api-Secret-Token` header (C1)
- **Path Traversal Fix:** `restore_backup` sanitizes filenames via `os.path.basename` + dot detection (C2)
- **Token Masking:** Admin API `/api/admin/data` masks bot token (`****XXXX`) instead of leaking it (C3)
- **Rate Limiting:** `slowapi` added — all endpoints rate-limited (webhook 60/min, admin 30/min, push 10/min, etc.) (C4)
- **Admin Token Security:** Removed query-parameter `?t=` — only `X-Admin-Token` header accepted; `secrets.compare_digest` used everywhere (H1, H2)
- **Pydantic Validation:** 8 endpoints migrated from `dict = Body()` to strict Pydantic models with regex patterns and bounds (H3)
- **SSRF Protection:** `fetch_custom` blocklist now uses `ipaddress` module, covers all private ranges (RFC 1918, cloud metadata `169.254.169.254`, IPv6) (H4)
- **Async HTTP:** Replaced blocking `requests.post` in webhook handler with `httpx.AsyncClient` (H5)

### 🐳 Docker & Supply-Chain Hardening
- `security_opt: no-new-privileges:true`, `cap_drop: [ALL]`, `pids_limit: 100` added to docker-compose
- `.dockerignore` fixed: `.venv/` excluded (342MB savings), expanded exclusions
- `bootstrap.py` TOCTOU race condition fixed (`os.O_CREAT | os.O_EXCL`)
- Trivy SARIF uploads to GitHub Security tab
- SLSA provenance + SBOM generation enabled
- `dependabot.yml` (pip + docker + github-actions, weekly)
- `.pre-commit-config.yaml` (ruff + pre-commit-hooks)
- CI: `pull_request` trigger, concurrency control, `ruff format --check`, `pytest --cov --cov-fail-under=30`
- Dockerfile: removed `dpkg --force-all --purge tar`, added OCI labels, reduced workers 4→2

### 🏗️ Refactoring
- `app/paths.py` — centralized data path constants
- `app/config_runtime.py` — cached config access with 30s TTL
- `app/reports/` package — extracted shared code from generate_*.py
- `app/_version.py` — single source of truth for version
- `db.py` — `init_db()` runs once (was called on every insert)
- Hardcoded personal Telegram ID removed from all fallbacks
- `get_air_raid_alert()` wrapped in `asyncio.to_thread`

### 📦 Dependencies
- `requests` 2.33.0 → 2.34.2
- `httpx` 0.27.0 → 0.28.1
- `pydantic-settings` 2.2.1 → 2.7.0
- `tzdata` 2025.1 → 2026a
- `slowapi` 0.1.1 added
- `matplotlib`, `numpy`, `pandas` pinned to exact versions

### 🧪 Tests
- 85 tests (+14 new): safety_net state machine, SSRF parser, path traversal
- Webhook secret 403 rejection test, rate limit test, edge cases

### 📊 Metrics
- Lines changed: +3,259 −2,577
- Files: 39 changed, 14 new
- Ruff: clean
- Bandit: Low-severity only (pre-existing subprocess with literal args)
