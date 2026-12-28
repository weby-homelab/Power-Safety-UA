# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.11.0] - 2026-12-28

### Features & Notifications
- **Telegram Schedule Reminders (#252):** Added opt-in pre-event reminders before scheduled outages and power returns (`app/schedule_reminders.py`, isolated `schedule_reminders_loop` every 30 s) with block interval/duration, emergency schedule suppression, early auto-delete after event or state switch, and state-save retry persistence. Contributed by `@maxindahouze`.
- **21:00–07:00 Silent Night Mode & Hardening (#252):** Added `schedule_reminder_night_silent` (default `true`) so channel reminders arrive silently during 21:00–07:00 `Europe/Kyiv`; added permanent Telegram 4xx delete detection in `app/telegram_client.py` to stop futile retry spam, admin tooltip note for delete rights, safe `.replace("{minutes}", ...)` rendering for custom `ui.text`, spring-DST duration clamp, `_unsaved["sent"]` dedup guard, `state_save_errors` metric increment, and `quiet_status == "quiet"` alignment.
- **Personal PWA Schedule Reminders & 24/7 Night-Shift Mode:** Added per-device Web Push reminder preferences (`POST /api/push/preferences`, modal in `templates/index.html` with UA/EN translations and visible toast) allowing users to opt in independently of Telegram channel settings and Quiet Mode (`5–60` min lead time, night policies: `silent`, `off`, or `always` 24/7 with sound and vibration).

### Security & Reliability
- **Hardened Web Push Subscription Storage & Endpoint Validation:** Added Pydantic HTTPS + SSRF/private/loopback endpoint validation (`app/models.py`), `fcntl.flock` locking and atomic `0600` writes (`app/push_service.py`), hashed endpoint deduplication in `AppState.pwa_schedule_reminders_sent`, automatic 404/410 expired subscription cleanup, and Service Worker `silent` handling without vibration (`static/service-worker.js`, `CACHE_NAME = power-safety-v3.11.0`).

## [3.10.0] - 2026-12-21

### Features & Multi-City Ukraine Support
- **Configurable Air-Raid Alert Locations (25 Ukrainian Cities & Regions):** Built on `@maxindahouze`'s PR #242 (Dnipro preset & configurable city selector) by consolidating location definitions into `app/locations.py` with verified `alerts.in.ua` v3 (`luid`, `lruid`, `loi`), JAAM, and Ubilling mappings for Kyiv (preserving strict isolation from Kyiv Oblast), Kyiv Oblast, Dnipro, Kryvyi Rih, Kharkiv, Odesa, Lviv, Zaporizhzhia, Mykolaiv, Vinnytsia, Poltava, Kremenchuk, Chernihiv, Sumy, Cherkasy, Zhytomyr, Khmelnytskyi, Rivne, Lutsk, Ivano-Frankivsk, Ternopil, Chernivtsi, Uzhhorod, Kropyvnytskyi, and Kherson (#232, #242, #246).
- **Disable Air-Raid Alerts Mode (`off`):** Added `location: "off"` (aliases `disabled`, `none`, or `enabled: false`) to skip alert API polling, silently close open alert intervals in `air_raid_log.json`, and hide `#alert-card` and `#alert-map-card` on the dashboard (#232, #246).
- **Admin City Presets & Schedule Source Controls:** Added dynamic city/operator presets in `GET /api/admin/data`, GitHub/Yasno enable toggles, Yasno operator selector (`25:902` Kyiv, `3:301` Dnipro DnEM, `3:303` Dnipro CEK, or custom IDs), `<datalist>` for `outage-data-ua` regions, and a one-click «Застосувати пресет міста» button in `templates/admin.html` (#246).

### Bug Fixes & Reliability
- **Retry-Safe Location Switching & Exactly-Once Recovery:** Tagged `air_raid_log.json` entries with `location`, derived `stored_location` from persisted `latest_state`, rolled back in-memory `state` on `save_state()` failure, and re-emitted unsent start notifications exactly-once upon recovery without closing or duplicating the new city's alert (#242, #246).
- **Legacy Coverage Safety & AQI Fallback Fix:** Honored JAAM dedicated city keys for Kharkiv and Zaporizhzhia while returning `unknown` (never a false all-clear) when legacy feeds lack city coverage; skipped empty/invalid GitHub regions cleanly in `app/parser_service.py`; fixed Open-Meteo AQI fallback in `app/reports/daily.py` to read `sources.air_quality`; and cleared `_api_status_cache` on admin config save (#242, #246).

## [3.9.41] - 2026-12-19

### Bug Fixes & Schedule Reliability
- **Schedule Source Migration & Accuracy:** Updated `GITHUB_URL` in `app/parser_service.py` from `Baskerville42/outage-data-ua` to `uapowerguardkit/outage-data-ua`, treated all-`'yes'` weekly presets (such as Kyiv's 60 active groups) as `pending` instead of false 24/7-ON schedules while preserving real regional presets, suppressed midnight rollover flapping for new `pending`/all-ON dates in `has_schedule_changed()`, and refreshed today/future entries in `schedule_history.json` from the priority source while preserving past dates (#243, #244).
- **Text Report Priority & Sync Metric Fix:** Updated `app/reports/text.py` to honor `advanced.data_sources.priority` instead of hardcoding `['github', 'yasno']`, and fixed `sync_schedules()` in `app/light_service.py` so `schedule_syncs_total{status="success"}` records successful local parsing (#243, #244).

## [3.9.40] - 2026-12-18

### Features & Telemetry
- **Human-Friendly Voltage Status Labels (DSTU EN 50160):** Replaced technical grid voltage wording across public Telegram notifications (`🟢 Світло з'явилося`, 10-minute live `📊 Моніторинг`, and finalized `📊 Підсумковий звіт`) with clear status indicators classified on the whole-volt rounded value (`✅ Напруга в нормі: 220 В` for 207–253 V, `⚠️ Напруга нижче/вище норми` for 170–206 / 254–265 V, `⚠️ Напруга нестабільна` for mixed daily excursions, and `✴️ Напруга критична` for <170 or >265 V), while clearing legacy default templates via `migrate_legacy_icons()` (#239, #240).

## [3.9.39] - 2026-12-17

### Bug Fixes & Telemetry
- **Whole-Volt Rounding & Unified Recovery Label:** Rounded formatted grid voltage values (`format_voltage_value`) to whole volts (`ROUND_HALF_UP`) across live monitoring (`⚡ Напруга (10 хв): ~215 В`), light restoration (`⚡ Напруга в мережі: 216 В`), and daily summaries (`сер. / мін. / макс.`), while unifying the `🟢 Світло з'явилося` label and migrating legacy default config keys (#236, #237).

## [3.9.38] - 2026-12-17

### Features & Telemetry
- **Grid Voltage Telemetry Ingestion (`GET /api/push/{key}`):** Added validated optional `voltage` and `avg_voltage` query parameters (`[50.0, 350.0]` V) with fault-isolated storage in `app/voltage_service.py` (`voltage_history.json`, `fcntl.flock` + atomic `0600` writes, 14-day retention) so storage failures never abort heartbeats (#233, #234).
- **Light Restoration Voltage Display:** Included `⚡ Середня напруга: ... В` (stabilization average) and `⚡ Напруга мережі: ... В` (live fallback) in `🟢 Світло з'явилося` Telegram notifications (`format_event_message`).
- **10-Minute Rolling Voltage & Daily Summary:** Added live 10-minute average grid voltage (`⚡ Напруга (10 хв): ~... В`, or outage fallback) to `📊 Моніторинг за DD.MM.YYYY` using unfloored report time, and full-day voltage summary (`сер. / мін. / макс.`) to `📊 Підсумковий звіт за DD.MM.YYYY`.

## [3.9.37] - 2026-11-02

### Bug Fixes & Reliability
- **Eliminated Duplicate Weekly Reports & Expanded Upload Timeout:** Configured `PHOTO_UPLOAD_TIMEOUT = (15, 75)` for photo uploads in `app/telegram_client.py` and dynamically scaled retry budgets to eliminate socket read timeouts during peak Telegram API load (#215).
- **Upload ReadTimeout Retry Suppression:** Prevented blind retries on upload read timeout to avoid duplicate photo dispatch when Telegram has already ingested the payload.
- **Weekly Report Deduplication & Atomic Superseding:** Enforced `is_weekly_delivered` check in `app/reports/weekly.py` to prevent redundant dispatches, and added atomic cleanup of superseded message IDs upon re-delivery.
- **Scheduler Retry Dampening:** Enforced worker session deduplication flag and 180s cooldown between weekly retry attempts in `app/light_service.py`.

## [3.9.36] - 2026-10-31

### Bug Fixes & Reliability
- **Eliminated Midnight Duplicate Graphic Reports:** Deferred initial Telegram graphic report creation during night hours (00:00 - 06:00) when power is normal (`t_down == 0`). This prevents duplicate graphic messages from being posted at 00:10 immediately after yesterday's 00:01 final summary (#213).
- **Prevented False-Fallback Duplicates on Transient Telegram Errors:** In `app/reports/daily.py`, updated `update_telegram_photo` to return the resulting message ID, and stopped blindly invoking `send_telegram_photo` when `editMessageMedia` encounters transient server errors (5xx) or network timeouts. Fallback message creation only occurs when the message is genuinely uneditable/deleted, updating `daily_report_id.json` with the new message ID.

## [3.9.35] - 2026-10-26

### Features & Reporting
- **Streamlined Live Rolling Daily Caption:** Cleaned up the 10-minute rolling Telegram daily report caption by displaying concise power elapsed metrics (`💡 Світло було`, `⚡ Світла не було`), real-time schedule compliance/balance (`⚖️ Графік: виконується (+X хв)`), active alert warning if an alert is currently in progress, and current air quality (`🌫️ Повітря зараз: {label} (AQI {val})`), eliminating visual clutter, 24h-normalized percentages, and inactive zero-duration alert rows (#211).
- **Enriched Final Daily Summary:** Retained and refined comprehensive 24-hour analytical breakdown for final archived reports (sent at 00:01 for past day) including full percentage distributions, complete air raid alert levels, and 24h AQI breakdown.

## [3.9.34] - 2026-10-25

### Bug Fixes & Reliability
- **Dedicated Worker Heartbeat:** Implemented `WORKER_HEARTBEAT_FILE` touched on worker startup and in each `_monitor_loop_iteration()` (throttled to 15s).
- **Worker Healthcheck Correction:** Updated `docker-compose.yml` healthcheck for `background-worker` to check `worker_heartbeat` freshness (< 120s) instead of `power_monitor_state.json`, eliminating false-positive `unhealthy` states during prolonged steady power or outages (#202).

## [3.9.33] - 2026-10-25

### Security & Dependencies
- **Resolved 43 Dependabot Security Alerts:** Upgraded Pillow to `13.0.0` to eliminate 41 Critical/High/Medium vulnerabilities (heap buffer overflows, use-after-free, DoS), pinned `certifi==2026.10.23` adhering to TLS security policies, and updated `opentelemetry-api` to `1.45.1` addressing unbounded tracestate parsing DoS.
- **Consolidated OpenTelemetry Ecosystem:** Bumped `opentelemetry-api`, `opentelemetry-sdk`, and `opentelemetry-exporter-otlp-proto-http` in lockstep to `1.45.1`, and instrumentations (`fastapi`, `requests`) to `0.66b1`, resolving inter-package dependency conflict.
- **Dependency Refresh:** Bumped `python-dotenv` to `1.2.4`, `starlette` to `1.7.0`, and `responses` to `0.26.3`.

## [3.9.32] - 2026-10-13

### Features & Scheduling
- **Scheduled Telegram Outage Notifications (07:00 & 22:00):** Scheduled morning outage notification to be sent at 07:00 for the current day, and evening notification to be sent at 22:00 exclusively for the next day's schedule ("без раннішнього").
- **Configurable Schedule Windows:** Added `morning_schedule_time` ("07:00") and `evening_schedule_time` ("22:00") in `Notifications` settings.
- **Target Date Holiday Separation:** Decoupled holiday check between morning and evening slots to prevent all-on current days from suppressing next-day evening schedule reports.

## [3.9.31] - 2026-10-09

### Bug Fixes & Reliability
- **Live Air Raid Alert Levels (Yellow & Red) Correction:** Switched default typed alert feed from stale/frozen endpoint to official live `https://api.alerts.in.ua/v3/alerts/active.json`.
- **Preserved Yellow Alert State from JAAM Overwrite:** Fixed issue where JAAM siren cross-check unconditionally overwritten Yellow air raid alerts with Red; now preserves explicit Yellow levels while maintaining Red fallback for untyped or missed sirens.
- **Alerts.in.ua v3 Compact Schema Support:** Added full support for compact v3 records (`al: 1` for Yellow, active records defaulting to Red sirens).

## [3.9.30] - 2026-10-09

### Features & UX Improvements
- **Modern Telegram Power Events Grammar:** Redesigned power outage and recovery messages with precise deviation (`⌛`), previous duration (`💡` / `❌`), and scheduled interval formatting (`⏱ (HH:MM-HH:MM)`).
- **Daily Air Raid Levels & AQI Breakdown:** Added detailed Yellow and Red alert durations and % of day, along with Air Quality Index (AQI) duration breakdown by status.
- **Weekly Report Refinements & Localized Analysis:** Fixed `-0 хв` negative zero glitch in Plan vs Fact, standardized duration formatting, added `telegram_weekly_analysis` toggle in `Notifications`, and replaced generic grid claims with realistic local power statistics.

## [3.9.29] - 2026-09-13

### Reliability & UX Fixes
- **Cross-Source Tomorrow Schedule Fallback & Accurate Outage Status (#178):** Fixed false "Графік невідомий" (`Schedule unknown`) status when power is on and no outages are scheduled. Added cross-source fallback for next day's schedule (e.g. falling back from YASNO pending state to DTEK/GitHub data) in both `get_schedule_context()` and `get_today_schedule_text()`. When light is currently on and all remaining slots of today have light, correctly returns "Відключення не плануються" (`No outages scheduled`) instead of "невідомий час".

## [3.9.28] - 2026-09-13

### Reliability & Bug Fixes
- **Transient UAV Alert Expiration & Finished State Filter (#176):** Resolved stuck yellow air raid alert state caused by indefinite scraping of transient UAV threat notices (`at: 3`) from eTryvoga. Added immediate filtering of finished records (`f` timestamp present), bounded transient threat notices to a 20-minute TTL, maintained 12-hour TTL for explicit official declarations, and added JAAM cross-verification so red alerts immediately supersede non-red statuses.

## [3.9.27] - 2026-09-12

### Reliability & Bug Fixes
- **Quiet Mode Air Raid Alert Suppression:** Fully suppressed all Telegram air raid alerts and outage notifications when Quiet Mode is active (`quiet_status == "quiet"` or `quiet_mode == "forced_on"`), ensuring zero noise in community chats during stable operation.
- **Admin Config Save Resiliency:** Resolved HTTP 422 validation errors on saving settings in `/admin` by accepting both flat and nested payloads in `AdminConfigRequest` schema (`get_app_config()`).
- **Masked Token Secret Hygiene:** Added sanitization preventing masked placeholder strings (`*` or `...`) from accidentally overwriting real bot tokens in `data/config.json`.

## [3.9.26] - 2026-09-11

### UI & Styling
- **Minimal Semantic Icons:** Unified and simplified semantic icons across dashboard cards, header status, and Telegram messages (`💡` light on, `⚡️` light off, `🟡` warning, `🔴` critical, `🟢` clear).
- **Runtime Icon Migration:** Added automated migration from legacy symbols to new semantic defaults while preserving custom user overrides.

## [3.9.25] - 2026-09-11

### Security & UX
- **Dedicated Admin Login Card:** Implemented mobile-first, rounded auth card matching system dark/light aesthetics with password field, visibility toggle, inline error messages, and hint guidance.
- **Session-Only Storage & URL Sanitization:** Stored admin tokens strictly in `sessionStorage`. Supported `#t=` fragment and `?t=`/`?token=` query parameters on initial entry with instantaneous URL sanitization via `history.replaceState`.
- **Central 403 Interceptor & Graceful Recovery:** Replaced DOM-wiping "Access Denied" error with polite non-blocking re-authentication prompt and seamless return to login card.
- **Header-Based Admin Authentication:** Updated `check_admin_token` to accept `X-Admin-Token` and `Authorization: Bearer <token>` headers; query parameters are deprecated with structured warning logging.
- **Payload & Console Secret Hygiene:** Removed raw `admin_token` from `/api/admin/data` response (returning masked token, boolean flag, and SHA-256 fingerprint); stopped printing raw token/link to console during first run.
- **CI Least Privilege & Release Hardening:** Restricted GitHub Actions top-level workflow permissions to `contents: read`, scoped `contents: write` and `security-events: write` to the build job, removed unnecessary `actions: write`, and made SBOM asset upload idempotent.

## [3.9.24] - 2026-09-11

### Reliability & Integrity
- **Delivery Persistence Transaction Gate:** Added `delivery_state_lock` with file-based locking (`fcntl.flock`) for cross-process synchronization between web app and background worker.
- **Atomic Rolling Message Deletion:** Gated deletion of superseded rolling messages strictly on confirmed delivery of final daily and scheduled weekly graphic reports.
- **Granular Air Raid Alert Durations:** Implemented independent per-level alert start times (`alert_start_times` dict) and simultaneous multi-threat clear notifications with backwards-compatible state recovery.
- **Process-Start Reconciliation State Machine:** Added 180-second outage threshold evaluation on service startup. Preserved active state on rapid reboots; transitioned stale restarts (>180s) to unknown status without false outage or restoration alerts.
- **Quality-Aware Power Duration Formatting:** Replaced `abs()` duration math with strict monotonic event time ordering, structured rollback warnings, and "невідомо" fallback on clock skew.
- **Automated Default Icon Migration:** Migrated exact legacy icons (`🟢`/`🔴`) to official lightbulb/lightning symbols (`💡`/`⚡️`) in runtime and bootstrap configs while preserving custom user icons.
- **Weekly Report Period Semantics:** Locked weekly report delivery to completed previous week during Monday 00:00–02:00 window, introduced `--completed-week` CLI flag, and enforced mid-week dry-run safeguards.
- **Telegram Bot Token Sanitization:** Stripped bot tokens and raw API URLs from error messages and logs in Telegram client.

## [3.9.23] - 2026-09-11

### Security & CI/CD
- **PR Candidate Image Scanning:** Hardened CI pipeline to build and scan candidate images locally (`power-safety-ua:ci-${{ github.sha }}`) instead of scanning previous release images.
- **Hard Vulnerability Gate:** Enforced blocking failure gate (`exit-code: 1`) on unfixed HIGH or CRITICAL vulnerabilities in both filesystem and container image Trivy scans.
- **Immutable Release Digest Scanning:** Added release workflow digest resolution to scan exact published multi-arch digests (`webyhomelab/power-safety-ua@sha256:...`).
- **Software Supply-Chain Attestation (SBOM & Provenance):** Enabled buildx SLSA provenance attestation and automated generation/upload of downloadable SPDX JSON SBOM assets to GitHub Releases.
- **Immutable Compose Image Parameter:** Parameterized `docker-compose.yml` with `${POWER_SAFETY_IMAGE:-webyhomelab/power-safety-ua:latest}` across both app and worker services for deterministic digest pinning.
- **Repository Protection Ruleset:** Configured active GitHub ruleset on `main` branch enforcing required pull requests, passing CI status checks, and blocking force pushes/deletions.

## [3.9.22] - 2026-09-11

### Fixed
- Restored Telegram delivery of final daily and scheduled weekly graphic reports during Quiet Mode (`telegram_daily_reports` and `telegram_weekly_reports`).
- Prevented Quiet Mode transition from deleting finalized daily/weekly graphic summaries.
- Made daily final report replacement fully transactional: new report must be delivered before superseding rolling message is deleted.
- Hardened Telegram client with bounded retries, 429 rate limit backoff, transient 5xx handling, and token-safe logging.
- Unified weekly report delivery onto `TelegramClient` and ensured web generation (`--output` / `--no-send`) is strictly send-free.
- Added persistent delivery state tracking (`data/report_delivery_state.json`) with retry windows for daily final (00:01–00:10) and weekly (00:15–00:25) reports, preventing duplicate sends on worker restart.
- Added user configuration toggles in Admin UI and Pydantic models with safe defaults (`true`).

## [3.9.21] - 2026-09-10

### Changed
- Unified the event visual grammar across reports, the live dashboard, and Telegram: solid fact strips, hatched planned outages, quiet clear states, explicit unknown states where availability is known, amber warnings, critical red alerts, and thin AQI strips.
- Preserved alert classification, report statistics, Telegram overrides, PWA behavior, and all existing report filenames.

### Compatibility
- Report statistics retain the legacy schedule fallback when availability metadata is absent; the live dashboard renders that unavailable schedule as `Unknown` instead of presenting it as a confirmed plan.

## [3.9.20] - 2026-09-09

### Fixed
- Fixed alert severity classification: drone threats (`"бпла"`, `"дрон"`, `"шахед"`) are now correctly classified as yellow warning level (`ALERT_TYPE_YELLOW`) instead of erroneously triggering red alert (`ALERT_TYPE_RED`).
- Resolved conflict where eTryvoga sent both a drone threat description (`"Загроза застосування БПЛА"`) and a yellow level indicator (`"Жовтий рівень тривоги"`), which previously caused the entire city to be marked as red alert.
- Added comprehensive regression test suite verifying standalone and companion UAV drone threats correctly resolve to yellow warning level.

## [3.9.19] - 2026-09-09

### Fixed
- Strictly isolated air raid alerts, threat levels, and notifications to Kyiv city only (`UID 31`, `м. Київ`), completely ignoring alerts in Kyiv Oblast (`loi: 8`).
- Air raid status, threat levels, and Telegram notifications no longer trigger when alerts sound exclusively in Kyiv Oblast.
- Updated JAAM cross-checks to evaluate strictly Kyiv city status (`is_alert_city`).
- Added comprehensive regression test suite ensuring alerts in Kyiv Oblast do not trigger active state or notifications.

## [3.9.18] - 2026-09-09

### Fixed
- Fixed stale/ghost air raid alerts in Kyiv caused by orphaned records in third-party typed feed (`v3/etryvoga/alerts/active.json`), by introducing a freshness filter (`age > 12h`) in `parse_typed_alerts`.
- Fixed JAAM API integration in `parse_alert_states` to recognize both `"м. Київ"` and `"Київ"` keys, ensuring official DSNS/AFU alerts and clear statuses are accurately detected.
- Added automatic fast cross-check with JAAM when typed feed reports clear, preventing missed or delayed official alerts.
- Sanitized anomalous alert duration calculation in Telegram notifications to prevent announcing obsolete/stale alert durations (> 12 hours).
- Made alert API endpoints (`ALERTS_API_URL`, `TYPED_ALERTS_API_URL`, `JAAM_ALERTS_API_URL`) configurable via environment variables.

### Security
- Patched Trivy code scanning container vulnerabilities by pinning `setuptools>=84.0.0` (CVE-2025-47273, CVE-2026-59890) and `msgpack>=1.2.2` (GHSA-6v7p-g79w-8964) in `Dockerfile` and `requirements.txt`.

### Documentation
- Updated `README.md` and `README_ENG.md` to eliminate documentation drift: added two-tier alert architecture, alerts data sources, notification bell, next-language toggle, SQLite WAL storage, and Prometheus metrics.
- Synchronized supported versions table in `SECURITY.md` and `docs/SECURITY.md` to reflect `v3.9.x`.
- Aligned version references across installation manuals (`docs/INSTRUCTIONS_INSTALL.md`, `docs/INSTRUCTIONS_INSTALL_ENG.md`).

## [3.9.17] - 2026-09-09

### Fixed
- Fixed Service Worker installation failure caused by missing `/static/dashboard_preview.jpg` in cache assets, which caused `navigator.serviceWorker.ready` to hang indefinitely and prevented notification bell UI (`🔕` ➔ `🔔`) from updating.
- Fixed notification toggle button (`#bell-btn`) to provide immediate UI feedback, reliable state persistence, and timeout-protected background push subscriptions.
- Updated language toggle button (`#lang-btn`) to display the NEXT language (EN when page is in Ukrainian, UA when page is in English) with localized tooltips.
- Made Service Worker cache installation resilient against individual asset errors.

## [3.9.16] - 2026-09-09

### Fixed
- Fixed fallback air raid alert sources (JAAM and Ubilling) overriding clear alerts as unknown, allowing proper cancellation and peace status detection when primary alerts.in.ua is unreachable.
- Fixed alert downgrade transition from Red to Yellow in Telegram notifications: now properly announces all-clear for red threat in Ukrainian and notes that yellow warning remains in effect.
- Restored fallback chain execution when typed alert payload fails schema validation.
- Reset stale alert start timestamp upon alert clearance to prevent inflated duration calculations.

## [3.9.15] - 2026-09-08

### Fixed
- Red alert intervals now render after yellow intervals, so immediate danger remains visible when levels overlap in daily and weekly charts.

## [3.9.14] - 2026-09-08

### Fixed
- Added self-healing for missing typed alert history: when live state is red/yellow but explicit history is incomplete, the missing transition is recorded and the daily/weekly charts are refreshed.

## [3.9.13] - 2026-09-08

### Fixed
- Typed red transitions are now recorded even when legacy untyped alert history contains an earlier active event; the dashboard card and daily/weekly graph history stay synchronized.

## [3.9.12] - 2026-09-08

### Fixed
- Restored full-height, full-width alert strips in daily and weekly graphical reports; removed artificial internal lanes and gaps that made yellow/red strips appear narrow and separated.

## [3.9.11] - 2026-09-08

### Added
- Added validated yellow warning-level and red immediate-danger air-raid states from Alerts.in.ua to the live dashboard card.
- Daily and weekly graphical reports now render yellow and red alert intervals with separate legends.
- Immediate Telegram alerts, daily report captions, and weekly summaries now include the alert level.

### Compatibility
- Legacy alert history without an explicit level remains readable and is treated as an official red alert.

## [3.9.5] - 2026-07-12

### Added
- Admin onboarding: on first install the app prints a ready-to-use admin-panel link (`http://localhost:5050/admin?t=<token>`) to the container logs/console exactly once (the token is generated and persisted on first run).
- Admin panel now shows the current admin token next to the "Reset admin token" button, with a **Copy** button (copies the full login link) and an **Open panel** link (opens the admin panel with the token on the current domain) — so the admin can reach the panel from any device/browser.
- `/api/admin/data` (already auth-protected) now returns the full `admin_token` for the authenticated admin.

## [3.9.4] - 2026-07-12

### Fixed
- Dashboard layout regression (v3.9.1–v3.9.3): the CSP `style-src`/`script-src` directives contained a per-request `nonce`, which makes browsers **ignore** `'unsafe-inline'`. As a result all inline `style="..."` attributes and JS-applied styles were blocked, breaking the dashboard layout (AQI number, AQI/temp/hum grid items, air-raid map sizing, mini-graphs). Removed the nonce from the CSP directives so `'unsafe-inline'` takes effect and the layout matches v3.9.0.
- Added `media-src` to the CSP so the notification "ding" sound (`assets.mixkit.co`) is allowed.

## [3.9.2] - 2026-07-09

### Fixed
- Push API (Webhook) section in admin panel now correctly displays URL and secret
- `secret_key` was redacted from `/api/admin/data` response, breaking the admin panel JS

## [3.9.1] - 2026-07-09

### Security
- SSRF fix: `follow_redirects=False` in parser_service (C3)
- Webhook fail-closed: empty `telegram_webhook_secret` returns 503 (H4)
- Admin token: removed `?t=` query param, header-only auth (M9)
- Rate-limit `key_func` now checks `X-Forwarded-For` before `get_remote_address` (M1)
- `load_state()`: `secret_key` init wrapped in `state_mgr` lock (M4)

### Changed
- BackgroundTasks: 11 sync calls migrated to `_safe_send_telegram` / `_safe_send_push_notification` with `asyncio.to_thread` (C2)
- Atomic file writes: temp+os.replace with `chmod 0o600` in all save paths (H1, H5)
- Cache invalidation: `invalidate_config_cache()` called after admin config changes (H3)
- TTL cache (3s) for `/api/status` endpoint reduces blocking file I/O (M2, M3)
- Removed Python SQLite layer: `app/db.py`, `tests/test_db.py`, `aiosqlite` dep (H2)
- Removed unused `pandas`, `numpy` dependencies (M5)
- Fixed `TelegramClient` double-encode of `reply_markup` (M8)
- Added `report_generation_errors` Prometheus metric (M10)

### Logging
- All `print()` calls converted to structlog: 78 occurrences across `app/` and `scripts/` (L1)

### CI/CD
- Added `pytest.ini` with testpaths configuration (M7)
- Coverage gate: 30% → 35% (current coverage 39%) (M6)

## [3.9.0] - 2026-07-08

### Added
- Centralized Prometheus metrics (`app/metrics.py`): HTTP request counters/durations, loop health/restarts, Telegram/push/schedule/air-raid counters
- Exponential backoff on all 4 background loops (`run_loop_with_backoff`, max 300s)
- Graceful shutdown on SIGTERM/SIGINT (`request_shutdown`)
- `/health/worker` endpoint

### Security
- Fix `SafetyNetReactRequest` regex to accept `down`/`tech` actions (safety-net UI was broken)
- Redact `secret_key` and `admin_token` from `/api/admin/data` response
- Add `state_mgr` lock for `event_log.json` writes in `admin_logs_delete`

### Changed
- Migrate 6 blocking TelegramClient calls in webhook to async `_async_telegram_post`
- Wrap `get_air_raid_alert()` in `asyncio.to_thread()` in alerts loop
- Make `admin_service_restart` Docker-aware (no hardcoded systemctl)
- Unify version sources across code, parser, and service worker
- Replace ~97 `print()` calls with structlog across 7 files
- Add `ThreadPoolExecutor(max_workers=4)` replacing `threading.Thread`
- Remove stale module-level TOKEN/CHAT_ID/ADMIN_CHAT_ID snapshots
- Add lazy getter helpers for Telegram config in reports

### CI/CD
- Add `requirements-dev.txt` with pinned dev dependencies
- Add Python 3.13 matrix, bump coverage threshold 30→50
- Add paths-ignore for docs/markdown to skip unnecessary builds
- Add Trivy image scan alongside filesystem scan
- Add anyio thread limiter config (100 threads)

### PWA & A11y
- Remove `user-scalable=no`/`maximum-scale=1.0` from viewport (WCAG 1.4.4)
- Add `<noscript>` fallback
- Fix manifest.json: remove broken `dashboard_preview.jpg`, add `lang`/`categories`
- Add `GZipMiddleware` for HTML compression
- Add `Cache-Control: no-store` to manifest.json and service-worker.js
- Add `/api/version` endpoint
- Add `notificationclose` listener to service worker

### Docs
- Add `CHANGELOG.md` (Keep a Changelog format)
- Add `SECURITY.md`
- Add `CODEOWNERS`

## [3.7.3] - 2026-07-07
### Fixed
- Restore `?t=` query-param support in `/admin` and `check_admin_token`
- Migrate admin.html API calls from `?t=` to `X-Admin-Token` header

## [3.7.2] - 2026-07-07
### Fixed
- CI: `tzdata==2026a` → `2026.2`
- CI: sync ruff version across local/CI
- Restore B404/B603/B607 bandit skips
### Changed
- Bump dependencies: fastapi 0.135.3→0.139.0, numpy 2.1.3→2.5.1, uvicorn 0.34.0→0.50.2, pydantic 2.13.0→2.13.4

## [3.7.1] - 2026-07-06
### Security
- Webhook secret validation (`X-Telegram-Bot-Api-Secret-Token`)
- Path traversal fix (`os.path.basename` + dot detection)
- Token masking (`****XXXX`)
- Rate limiting (slowapi)
- Pydantic validation (8 endpoints migrated from `dict=Body()`)
- SSRF protection (ipaddress module, all private ranges)
- Async HTTP (blocking requests.post → httpx.AsyncClient)
### Docker
- `security_opt: no-new-privileges`, `cap_drop: [ALL]`, `pids_limit: 100`
- `.dockerignore` fixed (`.venv/` excluded)
- SLSA provenance + SBOM generation
- `dependabot.yml`
### Refactoring
- `app/paths.py` — centralized data paths
- `app/config_runtime.py` — cached config with 30s TTL
- `app/reports/` package
- `app/_version.py` — single version source
- `db.py` — `init_db()` runs once
