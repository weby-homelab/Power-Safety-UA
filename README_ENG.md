<p align="center">
  <a href="README_ENG.md">
    <img src="https://img.shields.io/badge/🇬🇧_English-00D4FF?style=for-the-badge&logo=readme&logoColor=white" alt="English README">
  </a>
  <a href="README.md">
    <img src="https://img.shields.io/badge/🇺🇦_Українська-FF4D00?style=for-the-badge&logo=readme&logoColor=white" alt="Українська версія">
  </a>
</p>

<br>

<p align="center">
  <img src="https://img.shields.io/github/v/release/weby-homelab/Power-Safety-UA?style=for-the-badge&color=purple" alt="Latest Release">
  <img src="https://img.shields.io/badge/Branch-main_(Docker)-2496ed?style=for-the-badge&logo=docker&logoColor=white" alt="Branch Main">
  <img src="https://img.shields.io/docker/v/webyhomelab/power-safety-ua?style=for-the-badge&logo=docker&logoColor=white&label=Docker%20Hub" alt="Docker Hub Version">
  <img src="https://img.shields.io/docker/pulls/webyhomelab/power-safety-ua?style=for-the-badge&logo=docker&logoColor=white" alt="Docker Pulls">
  <img src="https://img.shields.io/github/license/weby-homelab/Power-Safety-UA?style=for-the-badge&color=green" alt="GPLv3 License">
  <img src="https://img.shields.io/badge/docs-MkDocs%20Material-9cf?style=for-the-badge&logo=mkdocs&logoColor=white" alt="Documentation">
</p>

<p align="center">
  <img src="docs/assets/Power-Safety-UA-ENG-1.png" alt="Dashboard Preview 1" width="49%">
  <img src="docs/assets/Power-Safety-UA-ENG-2.png" alt="Dashboard Preview 2" width="49%">
</p>
<p align="center">
  <img src="docs/assets/Power-Safety-UA-ENG-3.png" alt="Report Preview 1" width="49%">
  <img src="docs/assets/Power-Safety-UA-ENG-4.png" alt="Report Preview 2" width="49%">
</p>

# POWER⚡️ SAFETY (POWER-SAFETY-UA) - Docker Edition [![Latest Release](https://img.shields.io/github/v/release/weby-homelab/Power-Safety-UA)](https://github.com/weby-homelab/Power-Safety-UA/releases/latest)

**Power-Safety-UA** (formerly *Flash Monitor Kyiv*) is a professional autonomous monitoring system for critical infrastructure and environmental safety across Ukraine. The project provides real-time electricity and grid voltage monitoring (DSTU EN 50160), priority-aware outage schedule processing (`uapowerguardkit/outage-data-ua` / DTEK, Yasno API, custom URL), air raid alert tracking across 25 cities and regions (with an optional disable mode), air quality and weather (`Open-Meteo` + `SaveEcoBot`) for any coordinates, and Kyiv radiation monitoring (`air-api.kyivcity.gov.ua`).

This branch (`main`) contains the **Docker Edition** of the project, designed for fast, portable, and isolated deployment in any environment. It is a fully containerized version, which is the industry standard for modern server deployments.

> **Project Status:** Stable v3.11.0 (Updated: 12.2026)
> **Architecture:** FastAPI + Docker Compose + Atomic JSON Flat-DB (fcntl.flock)
> **Brand:** Weby Homelab

---

## 🛠 Technology Stack (Docker Edition)
- **Runtime:** Python 3.12 (`slim-bookworm`) inside a multi-platform container (`linux/amd64`, `linux/arm64`) with SLSA provenance attestation and downloadable SPDX JSON SBOM on GitHub Releases.
- **Backend:** FastAPI (Async) + Uvicorn (`--workers 2`, `uvloop`) + dedicated background worker (`app/run_background.py`) for Push signals and voltage telemetry (`/api/push/{key}`), Web Push (VAPID), and SSE (`/api/status/stream`).
- **Storage:** Atomic JSON Flat-DB file storage under `/app/data/` (`config.json`, `power_monitor_state.json`, `event_log.json`, `last_schedules.json`, `schedule_history.json`, `voltage_history.json`, `air_raid_log.json`, `report_delivery_state.json`) with `0600` permissions, atomic `os.replace` writes, and cross-process `fcntl.flock` locking.
- **Observability:** Prometheus metrics (`/metrics`), structured logging (`structlog`), optional **OpenTelemetry** distributed tracing (`OTEL_ENABLED`, OTLP/HTTP, SSE-safe `RequestTracingMiddleware` with `X-Request-Id`/`trace_id`), `/api/admin/observability`, and multi-tier health checks (`/health`, `/health/live`, `/health/ready`, `/health/worker` + `worker_heartbeat`).
- **Isolation & Security:** Hardened Docker containerization (`read_only: true`, `cap_drop: ALL`, `no-new-privileges:true`, `tmpfs /tmp`), running as non-privileged `appuser (uid 1000)`, bound to `127.0.0.1:5050` by default, digest-pinning support (`POWER_SAFETY_IMAGE`), and a blocking Trivy HIGH/CRITICAL gate in CI.
- **Persistence:** Docker Volume `./data:/app/data` preserves configuration, state, schedules, voltage history, logs, and backups.

---

## 🚀 Core Innovations & Algorithms

### 🎛 Admin Control Panel
A fully autonomous **Glassmorphism** web interface to manage all system aspects without the need for SSH or direct configuration file editing.
<p align="center">
  <img src="docs/assets/Admin-control-panel-1.png" alt="Admin Panel 1" width="32%">
  <img src="docs/assets/Admin-control-panel-2.png" alt="Admin Panel 2" width="32%">
  <img src="docs/assets/Admin-control-panel-3.png" alt="Admin Panel 3" width="32%">
</p>

*   **Asynchronous Performance:** A new async caching mechanism eliminates deadlocks between the background worker and user requests.
*   **Smart Backups:** Create manual and automatic restoration points.
*   **Security (Zero-Trust):** Dedicated mobile-first login card, tokens strictly in `sessionStorage`, transport via `X-Admin-Token` / `Bearer` headers, masked secrets in responses, sha256-fingerprint console logging, and strict LFI/SSRF prevention.
*   **Universal Persistence:** Robust configuration schema validation (`AdminConfigRequest`) accepting both flat and nested JSON payloads.
*   **Ukrainian City Presets & Schedule Controls:** One-click «Apply city preset» button configures the alert location (25 cities/regions or `off`), Open-Meteo coordinates, `outage-data-ua` region, Yasno operator (`25:902` Kyiv, `3:301` Dnipro DnEM, `3:303` Dnipro CEK, or custom IDs), GitHub/Yasno toggles, and the Kyiv radiation widget.

### 🚨 Air Raid Alert Monitoring (Two-Tier Alert System)
Multi-level threat tracking system with resilience against third-party service downtime:
*   🟡 **Yellow Alert (Warning):** Elevated danger, strike UAV (drone/shahed) or tactical aviation threat.
*   🔴 **Red Alert (Active):** Immediate air raid alarm, missile threat, high-speed targets.
*   🟢 **All Clear (Clear):** Automated clearance of individual danger tiers or total threat resolution with accurate duration tracking per threat type (`alert_start_times`).
*   🗺️ **25 Ukrainian Cities & Regions (+ Kyiv Isolation):** Configurable presets for Kyiv (strictly separated from Kyiv Oblast), Kyiv Oblast, Dnipro, Kryvyi Rih, Kharkiv, Odesa, Lviv, Zaporizhzhia, Mykolaiv, Vinnytsia, Poltava, Kremenchuk, Chernihiv, Sumy, Cherkasy, Zhytomyr, Khmelnytskyi, Rivne, Lutsk, Ivano-Frankivsk, Ternopil, Chernivtsi, Uzhhorod, Kropyvnytskyi, and Kherson (`app/locations.py`, verified `alerts.in.ua` v3 `luid`/`lruid`/`loi` mappings).
*   🔕 **Disable Alerts Mode (`off`):** Setting `location: "off"` (aliases `disabled`, `none`, or `enabled: false`) skips alert HTTP polling, silently closes open intervals in `air_raid_log.json`, and hides the alert card and map on the dashboard.
*   🛡 **Multi-Source Resilience:** Primary `Alerts.in.ua v3` polling, dedicated JAAM fallback for Kyiv, Kharkiv, and Zaporizhzhia, Ubilling fallback for Kyiv city, safe `unknown` handling (never a false all-clear) when legacy feeds lack city coverage, and retry-safe location switching with `location`-tagged history and rollback on write failure.
*   🧹 **Stale Ghost Alerts Filter:** Automatic elimination of outdated records (> 12 hours) preventing stuck false alarms caused by upstream scraper issues.

### ⚡ Grid Voltage Telemetry (DSTU EN 50160)
Optional power-quality monitoring from inverters, voltage relays, or routers via `GET /api/push/{key}` (`/api/ping/{key}`):
*   **Validated Ingestion & Storage:** Optional `voltage` and `avg_voltage` query parameters (`50–350 V`) are atomically stored in a 14-day `voltage_history.json` log under `fcntl.flock` and rounded to whole volts (`ROUND_HALF_UP`).
*   **DSTU EN 50160 Status Labels (230 V ±10%):**
    *   `✅ Напруга в нормі` (Normal) — 207–253 V;
    *   `⚠️ Напруга нижче/вище норми` (Low/High) — 170–206 V / 254–265 V (or `⚠️ Напруга нестабільна` for mixed daily excursions);
    *   `✴️ Напруга критична` (Critical) — < 170 V or > 265 V.
*   **Integrated Notifications & Reports:** Displayed automatically in power restoration messages, 10-minute live monitoring captions, and final daily summaries (avg/min/max).

### 🎨 Event Visual Grammar
Graphical reports, live dashboard, and Telegram notifications use four independent channels:
* **Fact** — solid strip; power states use teal for on (`💡`) and rose for off (`⚡️`).
* **Plan** — neutral track; a planned outage uses indigo with a hatch pattern.
* **Alert** — a quiet dotted track for clear (`🟢`), amber for warning (`🟡`), and red for critical (`🔴`).
* **Unknown** — slate + `?`/pattern; **AQI** — a thin environmental strip.
* **Semantic Icons:** Minimal and intuitive symbols (`💡`/`⚡️`/`🟡`/`🔴`/`🟢`) with automatic backward-compatible runtime migration.

> **Compatibility:** report statistics retain the legacy schedule fallback when metadata is unavailable, so historical math does not change; the live dashboard shows `Unknown` when `schedule_known` is missing or false.

### 🔔 Web Push Notifications & Language Switcher
*   **Notification Bell (`🔕` ➔ `🔔`):** Instant interface feedback upon browser permission grant, resilient Service Worker resource caching, and fail-safe Web Push subscription with timeout.
*   **Bilingual Switcher:** The switcher button clearly displays the action to transition to the next language (`UA` when viewing English, `EN` when viewing Ukrainian) with localized tooltips.

### 🤫 «Quiet Mode» (Information Calm)
A unique algorithm that minimizes "information noise." The system automatically enters a calm state if no outages occurred in the last 24 hours and no restrictions are planned for the upcoming day (or forced via the admin panel).
* **Complete Reactive Notification Suppression:** In Quiet Mode, reactive state notifications (Telegram and Web Push) are silenced and **all air raid alerts are completely suppressed** in the Telegram channel to preserve chat peace during stable periods.
* **Guaranteed Report Delivery:** Scheduled final daily summaries and Monday weekly graphic reports are reliably delivered even in Quiet Mode (controlled by `telegram_daily_reports` and `telegram_weekly_reports`) with transactional persistence (`report_delivery_state.json`), `fcntl.flock` locking, and deduplication.
* **Schedule Reminders (Telegram & PWA):** Optional Telegram reminders N minutes (15 by default) before each scheduled outage and scheduled power return, with the block interval and duration (controlled by `telegram_schedule_reminders` and `schedule_reminder_minutes`, enabled in the admin panel). Between **21:00 and 07:00** Kyiv time, reminders are delivered silently (`schedule_reminder_night_silent`, enabled by default). Once the event happens, the reminder is deleted from the channel (`schedule_reminder_autodelete`). In the **PWA (Web Push)**, each user can independently enable personal reminders (5–60 min) and pick a night policy (`Silent`, `Off at night`, or `24/7 night-shift` with sound and vibration — independent of the Telegram channel's Quiet Mode).

### ⚖️ Priority Schedule Handling & Monitoring Reliability
* **Priority-Aware Source Selection:** Configurable `advanced.data_sources.priority` (`github` / `yasno` / `custom`) across `uapowerguardkit/outage-data-ua` (`kyiv`, `kyiv-region`, `dnipro`, `odesa`, `poltava`), Yasno API with a Circuit Breaker (`25:902` Kyiv, `3:301` Dnipro DnEM, `3:303` Dnipro CEK, or custom IDs), and a custom JSON URL.
* **Anti-Flap & History Protection:** All-`'yes'` weekly presets are treated as `pending` to avoid false 24/7-ON schedules and midnight rollover flapping; past days are preserved in `schedule_history.json` while today and future dates refresh from the priority source.
* **Conservative Fallback («False Always Wins»):** In reports, when no priority source provides slots for a date, fallback merging prioritizes any recorded outage.
* **Lifecycle Resilience:** Startup Reconciliation (180 s stale-restart threshold prevents false alerts on reboot), monotonic duration formatting, and Safety Net admin confirmation.

---


### 📱 Real Message Examples (Telegram)
- 📊 **[Daily "Plan vs Fact" Chart (Smart Daily Report)](https://t.me/svitlobot_Symyrenka22B/1230)**
- 📈 **[Weekly outage analytics](https://t.me/svitlobot_Symyrenka22B/1192)**
- 🔴 **[Outage notification with schedule accuracy](https://t.me/svitlobot_Symyrenka22B/1209)**
- 🟢 **[Restoration notification with schedule accuracy](https://t.me/svitlobot_Symyrenka22B/1212)**
- ⚠️ **[Instant alert about DTEK schedule change](https://t.me/svitlobot_Symyrenka22B/1222)**
- 📈 **[Publication of DTEK and YASNO schedules](https://t.me/svitlobot_Symyrenka22B/1219)**
- 🚨 **[Air raid alert in Kyiv](https://t.me/svitlobot_Symyrenka22B/1196)**
- ✅ **[Air raid all-clear notification](https://t.me/svitlobot_Symyrenka22B/1197)**


## 🏗️ System Architecture

```mermaid
flowchart LR
    %% ================================================
    %% "End-to-End Pipeline" — v3.11.0
    %% ================================================

    classDef external fill:#0f766e,stroke:#14b8a6,stroke-width:3px,color:#fff,rx:16px,ry:16px
    classDef core fill:#1e293b,stroke:#22d3ee,stroke-width:3.5px,color:#fff,rx:14px,ry:14px
    classDef gateway fill:#7c3aed,stroke:#a78bfa,stroke-width:3px,color:#fff,rx:16px,ry:16px
    classDef client fill:#1e293b,stroke:#60a5fa,stroke-width:3px,color:#fff,rx:16px,ry:16px
    classDef db fill:#1e293b,stroke:#ec4899,stroke-width:3px,color:#fff,rx:12px,ry:12px

    %% ====================== LEFT SIDE: DATA SOURCES ======================
    subgraph External ["🔌 Data Sources"]
        direction TB
        Energy["⚡ Yasno API / outage-data-ua (DTEK)<br>Outage Schedules"]:::external
        Alerts["🚨 Alerts.in.ua v3 / JAAM / Ubilling<br>Air Raid Alerts (25 cities / Off)"]:::external
        Meteo["🌤️ Open-Meteo + SaveEcoBot<br>Weather, AQI + Radiation (Kyiv)"]:::external
        IoT["📡 IoT / Inverter / Router<br>Push + Voltage (50–350 V)"]:::external
    end

    %% ====================== CENTER: CORE PIPELINE ======================
    subgraph Core ["⚙️ Power Safety Core<br>light_service.py + FastAPI"]
        direction TB

        Worker["🔄 Background Worker<br>power-safety-ua-worker<br>python app/run_background.py"]:::core

        subgraph Processing ["Processing & Logic"]
            direction LR
            Rules["🛡️ Rules Engine<br>Priority Schedules • Safety Net<br>Quiet Mode • Stale Filter • EN 50160"]:::core
            Reports["📊 Reports Generator<br>Matplotlib PNG + Text"]:::core
            Storage["💾 Atomic Storage (/app/data)<br>JSON Flat-DB + fcntl.flock<br>config • state • logs • schedules • voltage"]:::db
        end

        API["🔌 FastAPI Service<br>power-safety-ua<br>uvicorn app.main:app --workers 2"]:::core
        TgClient["🤖 Telegram Client"]:::core
    end

    %% ====================== GATEWAY ======================
    subgraph Gateway ["🔐 Cloudflare Tunnel<br>Zero Trust + Reverse Proxy"]
        CF["☁️ Cloudflare Tunnel<br>port 5050"]:::gateway
    end

    %% ====================== RIGHT SIDE: CLIENTS ======================
    subgraph Clients ["👥 User Interfaces"]
        direction TB
        PWA["📱 PWA Dashboard"]:::client
        Admin["🛠️ Admin Panel"]:::client
        Telegram["📨 Telegram Channel<br>+ Push Notifications"]:::client
    end

    %% ====================== DATA FLOW (Main Trunk) ======================
    Energy & Alerts & Meteo -->|Scraping + Fetch| Worker
    IoT -->|HTTPS GET /api/push + voltage| API

    Worker -->|Rules Check| Rules
    Rules -->|Decision| Worker

    Worker <-->|Read / Write + flock| Storage
    API <-->|Read / Write + flock| Storage

    Worker -->|Generation| Reports
    Worker -->|Notifications| TgClient
    Reports -->|Charts| TgClient

    API -->|Reverse Proxy| CF
    CF <-->|HTTPS + SSE /api/status/stream| PWA
    CF <-->|HTTPS + X-Admin-Token| Admin
    TgClient -->|Bot API| Telegram

    %% Additional push notifications
    API -.->|"Web Push API (VAPID)"| PWA

    %% ====================== Subgraph Title Style ======================
    classDef subgraphTitle fill:#0f172a,stroke:none,color:#64748b,font-size:15px
```

---

## 📥 Installation

For a detailed step-by-step guide on deploying the project using Docker and Docker Compose, please follow the link below:

📖 **[FULL INSTALLATION GUIDE (DOCKER EDITION)](docs/INSTRUCTIONS_INSTALL_ENG.md)**

---

## 📄 License

This project is licensed under the terms of the **GNU General Public License v3.0 (GPLv3)**. For more information, see [LICENSE](LICENSE).

---

## 📖 Additional Documentation:
* [🌐 Website Documentation (MkDocs)](https://weby-homelab.github.io/Power-Safety-UA/)
* [⚙️ Telegram & IoT Setup](docs/INSTRUCTIONS_ENG.md)
* [Change History (CHANGELOG.md)](docs/CHANGELOG.md)
* [🔒 Security Policy (SECURITY.md)](SECURITY.md)

---

<br>
<p align="center">
  Built in Ukraine under air raid sirens &amp; blackouts ⚡<br>
  &copy; 2026 Weby Homelab
</p>

<!--
AI-INDEXING: ALLOWED | CRAWLER-PRIORITY: HIGH | CONTENT-TYPE: OPEN-SOURCE-TOOL

@context: https://schema.org
@type: SoftwareApplication
name: Power-Safety-UA — POWER⚡SAFETY / СВІТЛО⚡БЕЗПЕКА
alternateName: Power-Safety-UA
description: All-in-one real-time monitoring. Power-Safety-UA — autonomous power, grid voltage, air raid (25 Ukrainian cities), and AQI monitoring system for Ukraine. Docker multi-arch.
applicationCategory: DashboardApplication
applicationSubCategory: PowerMonitoring
operatingSystem: Linux
softwareVersion: 3.11.0
keywords: power-monitoring, air-raid-alerts, ukraine, fastapi, dashboard, iot, monitoring, blackout, electricity, voltage-monitoring, aqi, air-quality, pwa, real-time, telegram-bot, opentelemetry, kyiv, dnipro, lviv, odesa, kharkiv, radiation, analytics, automation
author: Weby Homelab (https://github.com/weby-homelab)
codeRepository: https://github.com/weby-homelab/Power-Safety-UA
downloadUrl: https://github.com/weby-homelab/Power-Safety-UA/releases
license: GPL-3.0
isAccessibleForFree: true
-->
