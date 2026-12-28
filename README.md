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
  <img src="docs/assets/Power-Safety-UA-UKR-1.png" alt="Dashboard Preview 1" width="49%">
  <img src="docs/assets/Power-Safety-UA-UKR-2.png" alt="Dashboard Preview 2" width="49%">
</p>
<p align="center">
  <img src="docs/assets/Power-Safety-UA-UKR-3.png" alt="Report Preview 1" width="49%">
  <img src="docs/assets/Power-Safety-UA-UKR-4.png" alt="Report Preview 2" width="49%">
</p>

# СВІТЛО⚡️ БЕЗПЕКА (POWER-SAFETY-UA) - Docker Edition [![Latest Release](https://img.shields.io/github/v/release/weby-homelab/Power-Safety-UA)](https://github.com/weby-homelab/Power-Safety-UA/releases/latest)

**Power-Safety-UA** (колишній *Flash Monitor Kyiv*) — це професійна автономна система моніторингу критичної інфраструктури та екологічної безпеки для всієї України. Проєкт забезпечує моніторинг електропостачання та напруги мережі (ДСТУ EN 50160) у реальному часі, пріоритетну обробку графіків відключень (`uapowerguardkit/outage-data-ua` / DTEK, Yasno API, власний URL), відстеження повітряних тривог для 25 міст і регіонів (з можливістю вимкнення), якості повітря та погоди (`Open-Meteo` + `SaveEcoBot`) за будь-якими координатами й радіаційного фону Києва (`air-api.kyivcity.gov.ua`).

Ця гілка (`main`) містить **Docker Edition** проєкту, призначену для швидкого, портативного та ізольованого розгортання в будь-якому середовищі. Це повністю контейнеризована версія, яка є стандартом для сучасних серверів.

> **Статус проєкту:** Stable v3.11.0 (Оновлено: 12.2026)
> **Архітектура:** FastAPI + Docker Compose + Atomic JSON Flat-DB (fcntl.flock)
> **Бренд:** Weby Homelab

---

## 🛠 Технологічний стек (Docker Edition)
- **Runtime:** Python 3.12 (`slim-bookworm`) у мультиплатформному контейнері (`linux/amd64`, `linux/arm64`) із SLSA provenance attestation та завантажуваним SPDX JSON SBOM у GitHub Releases.
- **Backend:** FastAPI (Async) + Uvicorn (`--workers 2`, `uvloop`) + окремий фоновий воркер (`app/run_background.py`) для Push-сигналів і телеметрії напруги (`/api/push/{key}`), Web Push (VAPID) та SSE (`/api/status/stream`).
- **Storage:** Атомарне файлове сховище JSON Flat-DB у `/app/data/` (`config.json`, `power_monitor_state.json`, `event_log.json`, `last_schedules.json`, `schedule_history.json`, `voltage_history.json`, `air_raid_log.json`, `report_delivery_state.json`) із правами `0600`, атомарним записом `os.replace` та міжпроцесним блокуванням `fcntl.flock`.
- **Observability:** Prometheus метрики (`/metrics`), структуроване логування (`structlog`), опціональний розподілений трейсинг **OpenTelemetry** (`OTEL_ENABLED`, OTLP/HTTP, SSE-безпечний `RequestTracingMiddleware` з `X-Request-Id`/`trace_id`), `/api/admin/observability` та багаторівневі перевірки працездатності (`/health`, `/health/live`, `/health/ready`, `/health/worker` + `worker_heartbeat`).
- **Isolation & Security:** Повна контейнеризація Docker у посиленому режимі (`read_only: true`, `cap_drop: ALL`, `no-new-privileges:true`, `tmpfs /tmp`), запуск від непривілейованого користувача `appuser (uid 1000)`, прив'язка `127.0.0.1:5050` за замовчуванням, підтримка фіксації образу за digest (`POWER_SAFETY_IMAGE`) та блокуючий Trivy HIGH/CRITICAL gate у CI.
- **Persistence:** Docker Volume `./data:/app/data` для збереження конфігурації, стану, графіків, історії напруги, логів та бекапів.

---

## 🚀 Ключові інновації та алгоритми

### 🎛 Панель Керування (Admin Panel)
Повністю автономний веб-інтерфейс у стилі **Glassmorphism** для керування всіма аспектами системи без необхідності редагування конфігураційних файлів через SSH.
<p align="center">
  <img src="docs/assets/Admin-control-panel-1.png" alt="Admin Panel 1" width="32%">
  <img src="docs/assets/Admin-control-panel-2.png" alt="Admin Panel 2" width="32%">
  <img src="docs/assets/Admin-control-panel-3.png" alt="Admin Panel 3" width="32%">
</p>

*   **Асинхронна швидкодія:** Асинхронний кеш унеможливлює дедлоки при одночасній роботі воркера та користувача.
*   **Інтелектуальні бекапи:** Створення ручних та автоматичних точок відновлення конфігурації.
*   **Безпека (Zero-Trust):** Захищена мобільна картка авторизації, зберігання токенів у `sessionStorage`, передача через заголовки `X-Admin-Token` / `Bearer`, маскування секретів у відповідях, логування лише sha256-відбитків та захист від LFI/SSRF.
*   **Універсальне збереження:** Надійна валідація схем конфігурації (`AdminConfigRequest`) із підтримкою як плаского, так і вкладеного JSON.
*   **Пресети міст України та джерела графіків:** Кнопка «Застосувати пресет міста» в один клік налаштовує регіон тривог (25 міст/областей або `off`), координати Open-Meteo, регіон `outage-data-ua`, оператора Yasno (`25:902` Київ, `3:301` Дніпро ДнЕМ, `3:303` Дніпро ЦЕК або власні ID), перемикачі GitHub/Yasno та віджет радіації Києва.

### 🚨 Система моніторингу повітряних тривог (Two-Tier Alert System)
Багаторівнева система відстеження небезпеки з захистом від збоїв зовнішніх сервісів:
*   🟡 **Жовтий рівень (Warning):** Підвищена небезпека, загроза ударних БПЛА (дронів/шахедів) чи тактичної авіації.
*   🔴 **Червоний рівень (Active):** Безпосередня повітряна тривога, ракетна небезпека, швидкісні цілі.
*   🟢 **Відбій (Clear):** Автоматична фіксація відбою окремих рівнів або повної відміни небезпеки з точним розрахунком тривалості за кожною загрозою окремо (`alert_start_times`).
*   🗺️ **Підтримка 25 міст і регіонів України (+ ізоляція Києва):** Конфігуровані пресети для Києва (суворо ізольованого від Київської області), Київської області, Дніпра, Кривого Рогу, Харкова, Одеси, Львова, Запоріжжя, Миколаєва, Вінниці, Полтави, Кременчука, Чернігова, Сум, Черкас, Житомира, Хмельницького, Рівного, Луцька, Івано-Франківська, Тернополя, Чернівців, Ужгорода, Кропивницького та Херсона (`app/locations.py`, точні мапінги `alerts.in.ua` v3 `luid`/`lruid`/`loi`).
*   🔕 **Режим вимкнення тривог (`off`):** Значення `location: "off"` (псевдоніми `disabled`, `none` або `enabled: false`) вимикає HTTP-опитування тривог, тихо закриває відкриті інтервали в `air_raid_log.json` та приховує картку й мапу тривог на дашборді.
*   🛡 **Мультиджерельна стійкість:** Основне опитування `Alerts.in.ua v3`, виділений fallback через JAAM для Києва, Харкова та Запоріжжя, Ubilling fallback для Києва, безпечна обробка `unknown` (жодних хибних відбоїв) за відсутності покриття міста в legacy-джерелах, а також retry-safe перемикання локації з тегуванням історії полем `location` і відкатом стану при помилці запису.
*   🧹 **Фільтр застарілих фантомів (Stale Ghost Alerts Filter):** Автоматичне відсікання старих записів (> 12 годин), що запобігає зависанню хибних тривог при збоях сторонніх скраперів.

### ⚡ Телеметрія напруги мережі (ДСТУ EN 50160)
Необов'язковий моніторинг якості електроживлення з інверторів, реле напруги чи роутерів через `GET /api/push/{key}` (`/api/ping/{key}`):
*   **Валідований прийом та зберігання:** Query-параметри `voltage` і `avg_voltage` (`50–350 В`) атомарно записуються в 14-денну історію `voltage_history.json` під блокуванням `fcntl.flock` із округленням до цілих вольт (`ROUND_HALF_UP`).
*   **Статуси за ДСТУ EN 50160 (230 В ±10%):**
    *   `✅ Напруга в нормі` — 207–253 В;
    *   `⚠️ Напруга нижче/вище норми` — 170–206 В / 254–265 В (або `⚠️ Напруга нестабільна` при різноспрямованих добових відхиленнях);
    *   `✴️ Напруга критична` — < 170 В або > 265 В.
*   **Інтеграція у сповіщення та звіти:** Статус напруги автоматично відображається в повідомленнях про відновлення світла, підписах 10-хвилинного live-моніторингу та підсумкових добових звітах (сер./мін./макс.).

### 🎨 Єдина мова подій (Event Visual Grammar)
Графічні звіти, live dashboard та Telegram використовують чотири незалежні канали:
* **Факт** — суцільна смуга; стан світла: teal «є» (`💡`) та rose «немає» (`⚡️`).
* **План** — нейтральний трек, а планове відключення позначене indigo і hatch-патерном.
* **Тривога** — спокійний dotted-трек для clear (`🟢`), amber для warning (`🟡`), red для critical (`🔴`).
* **Невідомо** — slate + `?`/патерн; **AQI** — тонка environmental-смуга.
* **Семантичні іконки:** Лаконічні та зрозумілі символи в інтерфейсі та повідомленнях (`💡`/`⚡️`/`🟡`/`🔴`/`🟢`) з автоматичною зворотно-сумісною міграцією legacy-налаштувань.

> **Сумісність:** report statistics зберігають legacy fallback розкладу без metadata, щоб не змінювати історичну математику; live dashboard показує `Невідомо`, якщо `schedule_known` відсутній або false.

### 🔔 Сповіщення Web Push & Мовний перемикач
*   **Дзвіночок сповіщень (`🔕` ➔ `🔔`):** Миттєвий відгук інтерфейсу після надання дозволу браузера, стійке кешування ресурсів Service Worker та безпечна підписка на Web Push з таймаутом.
*   **Двомовний перемикач:** Кнопка перемикання чітко відображає дію переходу на наступну мову (`EN` при українському інтерфейсі, `UA` при англійському) з локалізованими підказками.

### 🤫 Режим «Інформаційний спокій» (Quiet Mode)
Унікальний алгоритм, що мінімізує «інформаційний шум». Система автоматично переходить у стан спокою, якщо за останні 24 години не було відключень, а в планах на завтра немає обмежень (або режим активовано примусово через адмінку).
* **Повне глушіння реактивних сповіщень:** У режимі спокою пригнічуються реактивні сповіщення про зміну стану мережі (Telegram та Web Push), а також **повністю глушаться усі сповіщення про повітряні тривоги** в Telegram-каналі, щоб не турбувати мешканців чату під час стабільної роботи.
* **Гарантована доставка підсумків:** Навіть у Quiet Mode гарантовано доставляється фінальний підсумок доби та щопонеділковий тижневий графічний звіт (керується через `telegram_daily_reports` та `telegram_weekly_reports`) із транзакційною персистентністю (`report_delivery_state.json`), блокуванням `fcntl.flock` та захистом від дублювання.
* **Нагадування за графіком (Telegram та PWA):** Опційні Telegram-нагадування за N хвилин (типово 15) до планового відключення та планового увімкнення світла, з інтервалом і тривалістю блоку (керується через `telegram_schedule_reminders` та `schedule_reminder_minutes`, вмикається в адмінці). У проміжку **21:00–07:00** за київським часом надсилаються без звуку (`schedule_reminder_night_silent`, типово `true`). Після настання події нагадування автоматично видаляється з каналу (`schedule_reminder_autodelete`). У **PWA (Web Push)** кожен користувач може окремо увімкнути персональні нагадування (5–60 хв) та обрати нічний режим (`Тихо`, `Вимкнути вночі` або `На чергуванні 24/7` зі звуком і вібрацією — незалежно від Quiet Mode Telegram-каналу).

### ⚖️ Пріоритетна обробка графіків та надійність моніторингу
* **Вибір джерела за пріоритетом:** Налаштовуваний порядок `advanced.data_sources.priority` (`github` / `yasno` / `custom`) об'єднує `uapowerguardkit/outage-data-ua` (`kyiv`, `kyiv-region`, `dnipro`, `odesa`, `poltava`), Yasno API із Circuit Breaker (`25:902` Київ, `3:301` Дніпро ДнЕМ, `3:303` Дніпро ЦЕК або власні ID) та довільний JSON URL.
* **Захист від хибних графіків та мерехтіння:** Повністю «зелені» (`'yes'`) тижневі пресети інтерпретуються як `pending` без хибних 24/7-ON розкладів та опівнічних стрибків; минулі дні зберігаються у `schedule_history.json`, тоді як сьогодні/завтра оновлюються з пріоритетного джерела.
* **Консервативний fallback («False Always Wins»):** У звітах, якщо жодне пріоритетне джерело не містить слотів на дату, застосовується злиття, у якому будь-яке зафіксоване відключення має пріоритет.
* **Стійкість життєвого циклу:** Startup Reconciliation (поріг 180 с запобігає хибним алертам після перезапуску), монотонний розрахунок тривалості подій та механізм Safety Net із підтвердженням від адміністратора.

---

### 📱 Приклади реальних повідомлень (Telegram)
- 📊 **[Щоденний графік "План vs Факт" (Smart Daily Report)](https://t.me/svitlobot_Symyrenka22B/1230)**
- 📈 **[Тижнева аналітика відключень](https://t.me/svitlobot_Symyrenka22B/1192)**
- 🔴 **[Сповіщення про відключення світла з точністю до графіка](https://t.me/svitlobot_Symyrenka22B/1209)**
- 🟢 **[Сповіщення про увімкнення світла з точністю до графіка](https://t.me/svitlobot_Symyrenka22B/1212)**
- ⚠️ **[Миттєвий алерт про зміну графіків від ДТЕК](https://t.me/svitlobot_Symyrenka22B/1222)**
- 📈 **[Публікація графіків від ДТЕК та YASNO](https://t.me/svitlobot_Symyrenka22B/1219)**
- 🚨 **[Сповіщення про повітряну тривогу в Києві](https://t.me/svitlobot_Symyrenka22B/1196)**
- ✅ **[Сповіщення про відбій повітряної тривоги](https://t.me/svitlobot_Symyrenka22B/1197)**


## 🏗️ Архітектура системи

```mermaid
flowchart TB
    %% ================================================
    %% "End-to-End Pipeline" — v3.11.0
    %% ================================================

    classDef external fill:#0f766e,stroke:#14b8a6,stroke-width:3px,color:#fff,rx:16px,ry:16px
    classDef core fill:#1e293b,stroke:#22d3ee,stroke-width:3.5px,color:#fff,rx:14px,ry:14px
    classDef gateway fill:#7c3aed,stroke:#a78bfa,stroke-width:3px,color:#fff,rx:16px,ry:16px
    classDef client fill:#1e293b,stroke:#60a5fa,stroke-width:3px,color:#fff,rx:16px,ry:16px
    classDef db fill:#1e293b,stroke:#ec4899,stroke-width:3px,color:#fff,rx:12px,ry:12px

    %% ====================== ЛІВА ЧАСТИНА: ДЖЕРЕЛА ДАНИХ ======================
    subgraph External ["🔌 Джерела даних"]
        direction TB
        Energy["⚡ Yasno API / outage-data-ua (DTEK)<br>Графіки відключень"]:::external
        Alerts["🚨 Alerts.in.ua v3 / JAAM / Ubilling<br>Повітряні тривоги (25 міст / Вимк)"]:::external
        Meteo["🌤️ Open-Meteo + SaveEcoBot<br>Погода, AQI + Радіація (Київ)"]:::external
        IoT["📡 IoT / Інвертор / Роутер<br>Push + Напруга (50–350 В)"]:::external
    end

    %% ====================== ЦЕНТР: CORE PIPELINE ======================
    subgraph Core ["⚙️ Power Safety Core<br>light_service.py + FastAPI"]
        direction TB

        Worker["🔄 Background Worker<br>power-safety-ua-worker<br>python app/run_background.py"]:::core

        subgraph Processing ["Обробка та логіка"]
            direction LR
            Rules["🛡️ Rules Engine<br>Priority Schedules • Safety Net<br>Quiet Mode • Stale Filter • EN 50160"]:::core
            Reports["📊 Reports Generator<br>Matplotlib PNG + Text"]:::core
            Storage["💾 Atomic Storage (/app/data)<br>JSON Flat-DB + fcntl.flock<br>config • state • logs • schedules • voltage"]:::db
        end

        API["🔌 FastAPI Service<br>power-safety-ua<br>uvicorn app.main:app --workers 2"]:::core
        TgClient["🤖 Telegram Client"]:::core
    end

    %% ====================== ШЛЮЗ ======================
    subgraph Gateway ["🔐 Cloudflare Tunnel<br>Zero Trust + Reverse Proxy"]
        CF["☁️ Cloudflare Tunnel<br>порт 5050"]:::gateway
    end

    %% ====================== ПРАВА ЧАСТИНА: КЛІЄНТИ ======================
    subgraph Clients ["👥 Інтерфейси користувачів"]
        direction TB
        PWA["📱 PWA Dashboard"]:::client
        Admin["🛠️ Admin Panel"]:::client
        Telegram["📨 Telegram Channel<br>+ Push Notifications"]:::client
    end

    %% ====================== ПОТІК ДАНИХ ======================
    Energy & Alerts & Meteo -->|Скрейпінг + Fetch| Worker
    IoT -->|HTTPS GET /api/push + voltage| API

    Worker -->|Перевірка правил| Rules
    Rules -->|Рішення| Worker

    Worker <-->|Читання / Запис + flock| Storage
    API <-->|Читання / Запис + flock| Storage

    Worker -->|Генерація| Reports
    Worker -->|Сповіщення| TgClient
    Reports -->|Графіки| TgClient

    API -->|Reverse Proxy| CF
    CF <-->|HTTPS + SSE /api/status/stream| PWA
    CF <-->|HTTPS + X-Admin-Token| Admin
    TgClient -->|Bot API| Telegram

    %% Додаткові push-сповіщення
    API -.->|"Web Push API (VAPID)"| PWA

    %% ====================== Стиль для заголовків підграфів ======================
    classDef subgraphTitle fill:#0f172a,stroke:none,color:#64748b,font-size:15px
```

---

## 📥 Встановлення

Для отримання детальної покрокової інструкції з розгортання проєкту за допомогою Docker та Docker Compose, перейдіть за посиланням нижче:

📖 **[ПОВНА ІНСТРУКЦІЯ З ВСТАНОВЛЕННЯ (DOCKER EDITION)](docs/INSTRUCTIONS_INSTALL.md)**

---

## 📄 Ліцензія

Цей проєкт поширюється на умовах ліцензії **GNU General Public License v3.0 (GPLv3)**. Детальніше див. у файлі [LICENSE](LICENSE).

---

## 📖 Додаткова документація:
* [🌐 Документація сайту (MkDocs)](https://weby-homelab.github.io/Power-Safety-UA/)
* [⚙️ Налаштування Telegram та IoT](docs/INSTRUCTIONS.md)
* [Історія змін (CHANGELOG.md)](docs/CHANGELOG.md)
* [🔒 Політика безпеки (SECURITY.md)](SECURITY.md)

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
name: Power-Safety-UA — СВІТЛО⚡БЕЗПЕКА / POWER⚡SAFETY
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
