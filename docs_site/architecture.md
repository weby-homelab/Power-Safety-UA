# Architecture

Потік даних реалізовано як горизонтальний **End-to-End pipeline**.

```mermaid
flowchart LR
    subgraph External["🔌 Джерела даних"]
        direction TB
        Energy["⚡ Yasno API / outage-data-ua (DTEK)<br>Графіки відключень"]
        Alerts["🚨 Alerts.in.ua v3 / JAAM / Ubilling<br>Повітряні тривоги (25 міст / Вимк)"]
        Meteo["🌤️ Open-Meteo + SaveEcoBot<br>Погода, AQI + Радіація (Київ)"]
        IoT["📡 IoT / Інвертор / Роутер<br>Push + Напруга (50–350 В)"]
    end

    subgraph Core["⚙️ Power Safety Core"]
        direction TB
        Worker["🔄 Background Worker<br>app/run_background.py"]
        subgraph Processing["Обробка та логіка"]
            direction LR
            Rules["🛡️ Rules Engine<br>Priority Schedules • Safety Net<br>Quiet Mode • Stale Filter • EN 50160"]
            Reports["📊 Reports Generator<br>Matplotlib PNG + Text"]
            Storage["💾 Atomic Storage (/app/data)<br>JSON Flat-DB + fcntl.flock<br>config • state • logs • schedules • voltage"]
        end
        API["🔌 FastAPI Service<br>uvicorn app.main:app --workers 2"]
        TgClient["🤖 Telegram Client"]
    end

    subgraph Gateway["🔐 Cloudflare Tunnel"]
        CF["☁️ Cloudflare Tunnel<br>порт 5050"]
    end

    subgraph Clients["👥 Інтерфейси"]
        direction TB
        PWA["📱 PWA Dashboard"]
        Admin["🛠️ Admin Panel"]
        Telegram["📨 Telegram Channel"]
    end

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
    API -.->|"Web Push API (VAPID)"| PWA
```

## Компоненти

| Компонент | Файл | Роль |
| --- | --- | --- |
| API | `app/main.py` | FastAPI, ендпоінти, middleware, SSE (`/api/status/stream`). |
| Worker | `app/run_background.py` | Фоновий цикл опитування джерел та `worker_heartbeat`. |
| Rules Engine | `app/light_service.py` | Логіка графіків, Quiet Mode, Safety Net, тривоги, Startup Reconciliation. |
| Locations | `app/locations.py` | Пресети 25 міст і регіонів України (`alerts.in.ua` v3 / JAAM / Ubilling) та режим `off`. |
| Voltage | `app/voltage_service.py` | Валідація, `voltage_history.json` (14 днів), округлення й статуси ДСТУ EN 50160. |
| Storage | `app/storage.py` | Атомарний JSON Flat-DB (`0600`, `os.replace`) із міжпроцесним блокуванням `fcntl.flock`. |
| Parser | `app/parser_service.py` | Парсинг `outage-data-ua` (DTEK), Yasno API (Circuit Breaker), Custom URL, `schedule_history.json`. |
| Reports | `app/reports/` | Генерація добових, тижневих (PNG) і текстових звітів та `report_delivery_state.json`. |
| Telegram | `app/telegram_client.py` | Публікація сповіщень. |
| Push | `app/push_service.py` | Web Push (VAPID). |
| Observability | `app/observability.py` | Структуровані логи (`structlog`) + OpenTelemetry (`OTLP/HTTP`). |
| Metrics | `app/metrics.py` | Prometheus-метрики (`/metrics`). |

## Безпека контейнерів

`docker-compose.yml` застосовує: `no-new-privileges`, `cap_drop: ALL`,
`read_only: true`, `tmpfs`, не-root користувач `1000:1000`, обмеження ресурсів
CPU/RAM та healthcheck.
