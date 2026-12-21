# СВІТЛО⚡БЕЗПЕКА / POWER-SAFETY-UA

**Power-Safety-UA** (колишній *Flash Monitor Kyiv*) — професійна автономна система
моніторингу критичної інфраструктури та екологічної безпеки для всієї України.

Проєкт забезпечує:

- ⚡ Моніторинг електропостачання та напруги мережі (ДСТУ EN 50160) у реальному часі.
- 🗓 Пріоритетну обробку графіків відключень (`uapowerguardkit/outage-data-ua` / DTEK, Yasno API, власний URL).
- 🚨 Відстеження повітряних тривог для 25 міст і регіонів України (з ізоляцією Києва, режимом `off` та жовтим/червоним рівнями).
- 🔇 Режим спокою (Quiet Mode), що пригнічує реактивні сповіщення про мережу (Telegram та Web Push) і глушить тривоги в Telegram під час стабільної мережі.
- 🌫 Моніторинг якості повітря та погоди (`Open-Meteo` + `SaveEcoBot`) за будь-якими координатами й радіаційного фону Києва (`air-api.kyivcity.gov.ua`).
- 🔔 Сповіщення через Telegram та Web Push (VAPID).
- 📊 Автономну адмін-панель (Glassmorphism з токен-автентифікацією та пресетами міст в один клік) і PWA-дашборд.

!!! info "Статус проєкту"
    Stable (v3.10.0) · FastAPI + Docker Compose + Atomic JSON Flat-DB (fcntl.flock) · Python 3.12 ·
    Docker multi-arch (amd64 / arm64).

## Чому саме цей проєкт?

| Можливість | Опис |
| --- | --- |
| Автономність | Повністю працює локально, без зовнішніх залежностей для роботи. |
| Безпека | Zero-Trust, усунено LFI/Path Traversal, авторизація через `X-Admin-Token` та заголовок Bearer. |
| Точність | Пріоритетний вибір джерела графіків (`github` / `yasno` / `custom`), `pending`-захист від хибних 24/7-ON пресетів та консервативний fallback у звітах. |
| Спокій | Інтелектуальний Quiet Mode: глушіння реактивних сповіщень про мережу (Telegram і Web Push) та тривог у Telegram при стабільній мережі. |
| Надійність | Атомарне сховище JSON Flat-DB (`0600`, `os.replace`, `fcntl.flock`), транзакційна персистентність звітів і Startup Reconciliation (180 с). |
| Спостережуваність | Prometheus-метрики, структуровані JSON-логи, опціональний OpenTelemetry, `/api/admin/observability` та телеметрія напруги мережі (ДСТУ EN 50160). |

## Швидкий старт

```bash
git clone https://github.com/weby-homelab/Power-Safety-UA.git
cd Power-Safety-UA
cp .env.example .env   # заповніть TELEGRAM_BOT_TOKEN, SECRET_KEY, …
docker compose up -d
```

Детальніше — у розділі [Getting Started](getting-started.md).

## Навігація

- [Getting Started](getting-started.md) — повне розгортання через Docker.
- [Configuration](configuration.md) — усі змінні середовища.
- [Observability](observability.md) — логи, метрики, трасування.
- [API Reference](api-reference.md) — endpoints, Swagger, ReDoc.
- [Architecture](architecture.md) — схема потоку даних.
- [Contributing](contributing.md) — як зробити внесок.
- [FAQ](faq.md) — поширені питання.
