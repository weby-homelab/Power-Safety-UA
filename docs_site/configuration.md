# Configuration

Усі налаштування передаються через змінні середовища (файл `.env` або
Docker secrets у `/run/secrets`).

## Основні

| Змінна | За замовчуванням | Призначення |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | — | Токен Telegram-бота. |
| `TELEGRAM_CHANNEL_ID` | — | ID каналу для публікації (підтримує аліас `TELEGRAM_CHAT_ID`). |
| `TELEGRAM_WEBHOOK_SECRET` | — | Секрет для перевірки вебхуків Telegram API. |
| `ADMIN_CHAT_ID` | — | Чат для адміністративних сповіщень. |
| `DATA_DIR` | `data` | Каталог атомарного сховища JSON Flat-DB, логів, історії напруги та бекапів. |
| `SECRET_KEY` | — | Секрет сесій/API/Heartbeat (обов'язково задавати!). |
| `VAPID_PRIVATE_KEY` / `VAPID_PUBLIC_KEY` | — | Ключі Web Push (VAPID). |
| `VAPID_CONTACT_EMAIL` | `contact@weby.guru` | Контакт для VAPID. |
| `SCHEDULE_API_URL` | — | Кастомне джерело графіків відключень. |
| `TYPED_ALERTS_API_URL` | `https://api.alerts.in.ua/v3/alerts/active.json` | Основне джерело типізованих тривог Alerts.in.ua v3 (25 міст/регіонів, жовтий/червоний рівні). |
| `JAAM_ALERTS_API_URL` | `https://jaam.net.ua/alerts_statuses_v1.json` | Резервне джерело крос-перевірки тривог (виділені ключі для Києва, Харкова та Запоріжжя). |
| `ALERTS_API_URL` | `https://ubilling.net.ua/aerialalerts/` | Резервне legacy-джерело тривог (Ubilling; покриття міста Київ та області). |
| `RADIATION_FALLBACK_URL` | — | Опціональний JSON-endpoint із полем `radiation` для резервування київського датчика (`air-api.kyivcity.gov.ua`). |
| `POWER_SAFETY_IMAGE` | webyhomelab/power-safety-ua:latest | Іммутабельний тег або sha256 digest образу в Compose. |
| `ALLOWED_ORIGINS` | `https://power.srvrs.top,http://localhost:5050` | CORS-оріджини (через кому). |
| `PORT_BINDING` | `127.0.0.1` | Прив'язка порту контейнера (безпека). |

## Місто повітряних тривог

Місто для відстеження тривог задається в `config.json` (або в адмін-панелі,
блок «Гео та AQI» → «Місто тривог»):

```json
{"sources": {"air_raid": {"location": "dnipro"}}}
```

Щоб повністю вимкнути блок тривог і мапу на дашборді (та припинити опитування API
тривог), задайте `"location": "off"` або `"enabled": false`:

```json
{"sources": {"air_raid": {"location": "off", "enabled": false}}}
```

| Значення | Місто / режим | Покриття джерел |
| --- | --- | --- |
| `kyiv` (за замовчуванням) | м. Київ | Alerts.in.ua `luid 31`, JAAM та Ubilling «м. Київ» / «Київ». |
| `kyiv_region` | Київська область | Alerts.in.ua `luid 14` / `loi 8` і райони області, JAAM та Ubilling «Київська область». |
| `dnipro` | м. Дніпро | Alerts.in.ua: «м. Дніпро», Дніпровський район (`luid 44`), Дніпровська громада в ньому та загальнообласна тривога (`t="o"`, `luid 9`). JAAM/Ubilling мають лише область → при збої Alerts.in.ua стан буде `unknown`. |
| `kryvyi_rih` | м. Кривий Ріг | Alerts.in.ua: Криворізький район (`luid 46`), Криворізька громада. Legacy fallback → `unknown`. |
| `kharkiv` | м. Харків | Alerts.in.ua: `luid 6293` / `1293` та Харківська громада; JAAM: «м. Харків та Харківська територіальна громада»; Ubilling → `unknown`. |
| `zaporizhzhia` | м. Запоріжжя | Alerts.in.ua: `luid 5564` / `564` та Запорізька громада; JAAM: «м. Запоріжжя та Запорізька територіальна громада»; Ubilling → `unknown`. |
| `odesa`, `lviv`, `mykolaiv`, `vinnytsia`, `poltava`, `kremenchuk`, `chernihiv`, `sumy`, `cherkasy`, `zhytomyr`, `khmelnytskyi`, `rivne`, `lutsk`, `ivano_frankivsk`, `ternopil`, `chernivtsi`, `uzhhorod`, `kropyvnytskyi`, `kherson` | Обласні центри та Кременчук | Alerts.in.ua v3 (відповідне місто, його район, громада та загальнообласні тривоги `t="o"`). JAAM/Ubilling не мають окремого ключа міста → при збої Alerts.in.ua повертається `unknown`, а не хибний відбій. |
| `off` | Вимкнено | Без HTTP-запитів до API тривог; картка тривог і мапа приховуються на дашборді, відкриті інтервали в `air_raid_log.json` закриваються без сповіщень у Telegram. |

В адмін-панелі доступна кнопка **«Застосувати пресет міста»**, яка підставляє
координати (для погоди та Open-Meteo AQI), рекомендований регіон графіків і
вимкнення київського віджета радіації для інших міст (зміни застосовуються
лише після натискання «Зберегти»).

## Графіки відключень для інших міст

1. **Yasno API** (блок «Джерела та Дані» → «Оператор Yasno»):
   - Київ — ДТЕК Київські електромережі: `region_id=25`, `dso_id=902`
   - Дніпро — ДТЕК Дніпровські електромережі (ДнЕМ): `region_id=3`, `dso_id=301`
   - Дніпро — ЦЕК: `region_id=3`, `dso_id=303`
2. **GitHub (`outage-data-ua`)** (блок «Моніторинг» → «Регіон (GitHub)»):
   доступні регіони `kyiv`, `kyiv-region`, `dnipro`, `odesa`, `poltava`.
   Для інших міст залиште поле порожнім або вимкніть GitHub-джерело.
3. **Custom JSON URL** — власний endpoint із графіком відключень у форматі
   `{group: {date: {slots, status}}}`.
4. **Режим лише моніторингу світла** — вимкніть Yasno та GitHub; система
   відстежуватиме реальні відключення/увімкнення, напругу, погоду, AQI та тривоги.

## Телеметрія напруги (ДСТУ EN 50160)

Пристрій моніторингу (інвертор, реле напруги, роутер) може передавати
опціональні query-параметри `voltage` (миттєве значення) та `avg_voltage`
(середнє після стабілізації) у запитах `GET /api/push/{key}` або
`GET /api/ping/{key}`:

```text
GET /api/push/<SECRET_KEY>?voltage=221.5&avg_voltage=220.4
```

- **Валідація та зберігання:** приймаються значення в діапазоні `50–350 В`;
  вибірки атомарно записуються в `data/voltage_history.json` під блокуванням
  `fcntl.flock` і зберігаються протягом **14 днів**.
- **Округлення та пороги ДСТУ EN 50160 (230 В ±10%):** значення округлюються
  до цілих вольт (`ROUND_HALF_UP`):
  - `207–253 В` — `✅ Напруга в нормі`;
  - `170–206 В` або `254–265 В` — `⚠️ Напруга нижче/вище норми` (`⚠️ Напруга нестабільна` для різноспрямованих добових відхилень);
  - `< 170 В` або `> 265 В` — `✴️ Напруга критична`.
- **Відображення:** статус автоматично додається у сповіщення про відновлення
  світла, підписи 10-хвилинного live-моніторингу та фінальний добовий звіт
  (сер./мін./макс.).

## Спостережуваність (Observability)

| Змінна | За замовчуванням | Призначення |
| --- | --- | --- |
| `LOG_FORMAT` | `json` | Формат логів: `json` (Loki/ELK) або `console` (dev). |
| `LOG_LEVEL` | `INFO` | Рівень логування (DEBUG/INFO/WARNING/ERROR). |
| `OTEL_ENABLED` | `false` | Увімкнути OpenTelemetry-трасування (`true`/`1`). |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4318/v1/traces` | OTLP/HTTP endpoint колектора. |
| `OTEL_SERVICE_NAME` | `power-safety-ua` | Ім'я сервісу для колектора. |
| `ENVIRONMENT` | `production` | Середовище розгортання. |

!!! example "Приклад увімкнення трасування"
    ```dotenv
    OTEL_ENABLED=true
    OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318/v1/traces
    ENVIRONMENT=production
    ```

Докладніше — у розділі [Observability](observability.md).
