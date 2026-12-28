# Changelog / Історія змін (Bilingual/Двомовний)

## [v3.11.0] - 2026-12-28
- **Нагадування за графіком (Telegram + PWA) та режим чергування 24/7 (#252) (Schedule Reminders & 24/7 Night-Shift Mode):** На базі PR #252 від `@maxindahouze` додано ізольований воркер `schedule_reminders_loop()` з opt-in Telegram-нагадуваннями перед плановими відключеннями та увімкненнями, автовидаленням після події, нічним тихим режимом **21:00–07:00 (`Europe/Kyiv`)**, захистом від спаму перманентних 4xx при `delete_message`, безпечним `.replace("{minutes}", ...)` рендерингом, clamp тривалості для DST, страховкою `_unsaved["sent"]` та узгодженням `quiet_status == "quiet"`. Додатково реалізовано персональні нагадування у **PWA (Web Push)** через `POST /api/push/preferences` (5–60 хв, нічні політики `silent` / `off` / `always` для чергувань 24/7 незалежно від Quiet Mode Telegram), валідацію HTTPS/SSRF ендпоінтів, блокування `fcntl.flock` для `push_subscriptions.json`, хешовану дедуплікацію та підтримку `silent` у `service-worker.js`. / Built on `@maxindahouze`'s PR #252 with an isolated `schedule_reminders_loop()`, opt-in Telegram reminders with auto-delete, **21:00–07:00 (`Europe/Kyiv`)** silent night mode, permanent 4xx delete handling, safe `{minutes}` substitution, DST clamp, `_unsaved["sent"]` dedup guard, and `quiet_status == "quiet"` alignment. Added personal per-device **PWA Web Push** schedule reminders via `POST /api/push/preferences` (5–60 min lead time, `silent` / `off` / 24/7 `always` night-shift policies decoupled from Telegram Quiet Mode), HTTPS/SSRF endpoint validation, `fcntl.flock` subscription storage, hashed dedup keys, and Service Worker `silent` handling.

## [v3.10.0] - 2026-12-21
- **Повна підтримка міст України, вимкнення тривог та пресети в адмін-панелі (#232, #242, #246) (Full Multi-City Ukraine Support, Disable Alerts & City Presets):** На базі PR #242 від `@maxindahouze` (Дніпро та вибір міста тривог) винесено пресети в `app/locations.py` для 25 міст і регіонів України (перевірені `luid`/`lruid`/`loi` `alerts.in.ua` v3, JAAM та Ubilling). Додано режим повного вимкнення тривог (`off`), динамічні пресети в `/api/admin/data`, перемикачі GitHub/Yasno, вибір оператора Yasno (`25:902` Київ, `3:301` Дніпро ДнЕМ, `3:303` Дніпро ЦЕК), кнопку «Застосувати пресет міста», приховування картки тривог і мапи на дашборді, виправлення retry після збою `save_state()` з exactly-once відновленням сповіщень, коректний fallback `unknown` без хибного відбою, пропуск порожнього GitHub-регіону, виправлення AQI fallback у `daily.py` (`sources.air_quality`) та скидання `_api_status_cache` при збереженні конфігу. / Built on `@maxindahouze`'s PR #242 by introducing `app/locations.py` with 25 verified Ukrainian city/region presets, added `off` alert disabling mode, dynamic `/api/admin/data` presets, GitHub/Yasno toggles and operator selector (`25:902`, `3:301`, `3:303`), one-click city preset button, dashboard alert/map hiding when disabled, retry-safe state rollback with exactly-once alert recovery, safe `unknown` legacy fallback, empty GitHub region skip, `daily.py` AQI config fix, and `_api_status_cache` invalidation on config save.

## [v3.9.41] - 2026-12-19
- **Міграція джерела графіків, усунення хибних `24/7` та опівнічного шуму (#243, #244) (Schedule Source Migration, Pending Presets, Flapping & Metric Fixes):** Оновлено `GITHUB_URL` в `app/parser_service.py` на `uapowerguardkit/outage-data-ua`. Додано перевірку `_preset_has_outages()`: порожні (all-`'yes'`) тижневі пресети (усі 60 активних груп Києва) при відсутності дати у `fact` тепер повертаються як `pending` замість хибного `24/7 світло`, при збереженні реальних регіональних пресетів. `has_schedule_changed()` ігнорує нові rollover-дати без відключень/`pending`, прибираючи подвійний нічний тригер `00:00`/`00:10`. `schedule_history.json` зберігає минулі дати та оновлює поточний/майбутні дні з пріоритетного джерела без вічного залипання скасованих слотів. У `app/reports/text.py` враховано `advanced.data_sources.priority`, а в `app/light_service.py` виправлено облік `schedule_syncs_total{status="success"}` для локального парсингу. / Migrated `GITHUB_URL` to `uapowerguardkit/outage-data-ua`, returned `pending` for all-`'yes'` presets absent from `fact` while preserving real regional presets, suppressed midnight rollover flapping for new `pending`/all-ON dates, refreshed today/future `schedule_history.json` entries from the priority source while keeping past days intact, honored `advanced.data_sources.priority` in `text.py`, and fixed `schedule_syncs_total` local parsing status reporting.

## [v3.9.40] - 2026-12-18
- **Зрозумілі статуси напруги в Telegram-повідомленнях за ДСТУ EN 50160 (#239, #240) (Human-Friendly Voltage Status Labels):** Замінено технічне формулювання напруги в усіх публічних Telegram-сповіщеннях (`🟢 Світло з'явилося`, 10-хвилинний моніторинг та підсумковий добовий звіт) на зрозумілі статуси за ДСТУ EN 50160 (230 В ±10%, класифікація за округленим цілим значенням): `✅ Напруга в нормі` (207–253 В), `⚠️ Напруга нижче/вище норми` (170–206 / 254–265 В), `⚠️ Напруга нестабільна` (коливання в обидва боки за добу) та `✴️ Напруга критична` (<170 або >265 В), з автоочищенням старих дефолтних шаблонів у `config_runtime.py`. / Replaced technical voltage labels across public Telegram messages (light restoration, 10-min live monitoring, and daily summary) with DSTU EN 50160 status indicators (`✅ Напруга в нормі`, `⚠️ Напруга нижче/вище норми`, `⚠️ Напруга нестабільна`, `✴️ Напруга критична`) and legacy default config migration.

## [v3.9.39] - 2026-12-17
- **Округлення напруги та уніфікований підпис відновлення (#236, #237) (Whole-Volt Formatting & Unified Recovery Label):** Округлено відображення напруги в автоматичних повідомленнях до цілих вольт (`~215 В`, `216 В`, `сер. / мін. / макс.`) зі збереженням точності 0.1 В у сховищі `voltage_history.json`, уніфіковано рядок у сповіщенні `🟢 Світло з'явилося` до `⚡ Напруга в мережі: {voltage} В` і додано міграцію старих дефолтних ключів у `config_runtime.py`. / Rounded grid voltage formatting to whole volts across Telegram notifications and daily summaries while preserving 0.1 V precision in storage, unified the light-up label to `⚡ Напруга в мережі: {voltage} В`, and added legacy default config key migration.

## [v3.9.38] - 2026-12-17
- **Телеметрія та звітність напруги мережі (#233, #234) (Grid Voltage Telemetry, Recovery Alerts & Daily Reports):** Додано прийом і валідацію опціональних параметрів `voltage` та `avg_voltage` (`[50.0, 350.0]` В) у `GET /api/push/{key}` з ізольованим від збоїв збереженням у `voltage_history.json` (`fcntl.flock`, атомарний запис `0600`, зберігання 14 діб). У сповіщеннях `🟢 Світло з'явилося` відображається середня напруга стабілізації; у 10-хвилинному живому моніторингу (`📊 Моніторинг за ...`) додано середню напругу за останні 10 хв; у добовому підсумковому звіті додано зведення (`сер. / мін. / макс.`). / Added validated `voltage` and `avg_voltage` ingestion on `/api/push/{key}` with fault-isolated storage in `voltage_history.json`, stabilization average voltage in `Light Up` notifications, 10-minute rolling average in live daily monitoring, and min/avg/max grid voltage summary in finalized daily reports.

## [v3.9.37] - 2026-11-02
- **Ліквідація дублювання тижневих звітів, розширення таймауту завантаження фото та захист від ретраїв (#215) (Eliminate Duplicate Weekly Reports, Expand Upload Timeout & Enforce Atomic Superseding):** Налаштовано виділений таймаут `PHOTO_UPLOAD_TIMEOUT = (15, 75)` у `app/telegram_client.py` для надсилання фотозвітів, що ліквідує передчасні помилки ReadTimeout під час пікового навантаження серверів Telegram API. Заблоковано сліпі повторні запити при ReadTimeout завантаження файлу. У `app/reports/weekly.py` додано перевірку стану доставки `is_weekly_delivered` та атомарне видалення застарілих повідомлень. У `app/light_service.py` додано перевірку прапорця сесії та 180-секундний інтервал між спробами. / Expanded photo upload timeout to (15, 75), suppressed blind retries on upload ReadTimeout, enforced `is_weekly_delivered` check with atomic cleanup of superseded message IDs, and added 180s retry cooldown in worker scheduler.

## [v3.9.36] - 2026-10-31
- **Усунення дублювання нічних графічних звітів та безпечне оновлення фото (#213) (Eliminate Midnight Duplicate Graphic Reports & Resilient Photo Updates):** Відкладено створення початкового динамічного повідомлення-графіка у Telegram у нічні години (з 00:00 до 06:00), якщо електропостачання в нормі (`t_down == 0`). Це усуває повторне надсилання графіка о 00:10 одразу після фінального підсумкового звіту за минулу добу о 00:01. Крім того, виправлено обробку транзитних помилок Telegram (5xx/таймаути) в `app/reports/daily.py`: тепер тимчасовий збій редагування повідомлення не призводить до хибного створення дубліката нового повідомлення в каналі. / Deferred initial Telegram daily graphic report creation during night hours (00:00 - 06:00) when power is normal, preventing duplicate reports at 00:10 right after the 00:01 final summary. Fixed transient Telegram error handling in `update_telegram_photo` to avoid generating duplicate posts on temporary 5xx errors or timeouts.

## [v3.9.35] - 2026-10-26
- **Оптимізація та розділення денного моніторингу й фінального звіту (#211) (Streamlined Live Rolling Daily Caption & Enriched Final Summary):** Оптимізовано підпис до динамічного щоденного графіка, який оновлюється що 10 хв у Telegram: залишено виключно оперативні показники (фактичний баланс світла, виконання розкладу `⚖️ Графік: виконується (+X хв)`, індикатор активної тривоги та поточний рівень якості повітря AQI), усунуто шум, нерелевантні 24-годинні відсотки посеред дня та порожні нульові рівні. У фінальному зафіксованому звіті за добу (00:01) збережено вичерпну добову аналітику з розбивкою за рівнями небезпеки, частками доби та якістю повітря. / Streamlined 10-minute live rolling daily Telegram caption to eliminate noise and misleading 24h metrics, while preserving comprehensive 24h analytical breakdown for finalized daily reports.

## [v3.9.34] - 2026-10-25
- **Виділений Worker Heartbeat та коректний Healthcheck (#202) (Dedicated Worker Heartbeat & Reliable Healthcheck):** Впроваджено файл `worker_heartbeat`, який оновлюється при старті воркера та на кожній ітерації циклу моніторингу `_monitor_loop_iteration()` (з тротлінгом до 15с). Оновлено команду `healthcheck` у `docker-compose.yml` на перевірку свіжості `worker_heartbeat` (< 120с) замість `power_monitor_state.json`. Це повністю усуває помилково негативний стан `unhealthy` при тривалій стабільності живлення чи блекаутах без змін статусу. / Implemented dedicated `worker_heartbeat` and updated compose healthcheck to eliminate false-positive unhealthy states during prolonged steady power or outages.

## [v3.9.33] - 2026-10-25
- **Оновлення безпеки та залежностей (Security & Dependency Refresh):** Усунено 43 Dependabot alerts: оновлено Pillow до `13.0.0` (41 CVE: heap overflow, use-after-free, DoS), зафіксовано `certifi==2026.10.23` (TLS security policy) та `opentelemetry-api==1.45.1`. Синхронно оновлено стек OpenTelemetry (`opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-http` до `1.45.1`, інструментації FastAPI та Requests до `0.66b1`), а також оновлено `python-dotenv==1.2.4`, `starlette==1.7.0` та `responses==0.26.3`. / Resolved 43 Dependabot security alerts (Pillow 13.0.0, certifi, OpenTelemetry 1.45.1 + 0.66b1) and synchronized all dependencies.

## [v3.9.32] - 2026-10-13
- **Роздільні ранкові та вечірні графіки відключень у Telegram (Scheduled Telegram Outage Schedules):** Ранкове сповіщення з графіком надсилається о 07:00 для поточного дня (без нічних публікацій), а вечірнє сповіщення надсилається о 22:00 виключно для наступного дня («без раннішнього»). Додано параметри `morning_schedule_time` та `evening_schedule_time` у налаштування сповіщень. / Scheduled morning outage report at 07:00 (today only) and evening outage report at 22:00 (tomorrow only, without repeating current day).

## [v3.9.31] - 2026-10-09
- **Виправлення визначення рівнів повітряної тривоги (Live Air Raid Alert Levels):** Оновлено джерело типізованих тривог на офіційний робочий ендпоінт `https://api.alerts.in.ua/v3/alerts/active.json`, підтримано компактну схему v3 (`al: 1` для жовтого рівня), та ліквідовано баг затирання жовтого рівня бінарним сиренним фолбеком JAAM. / Updated typed alert feed to live Alerts.in.ua v3, supported compact schema, and prevented JAAM siren checks from overwriting explicit yellow alert levels.

## [v3.9.30] - 2026-10-09
- **Оновлений формат сповіщень та розширені звіти в Telegram (Telegram Events & Comprehensive Reports):** Впроваджено сучасну граматику сповіщень про світло (`🔴` / `🟢`, `⌛`, `⏱`), додано розбивку рівнів тривог (Жовтий/Червоний) та AQI у % від доби в щоденний звіт, додано налаштування `telegram_weekly_analysis` та виправлено локальні вердикти тижневого аналізу. / Redesigned Telegram power event grammar, enhanced daily reports with alert level and AQI breakdown, made weekly analysis configurable with realistic localized verdicts.

## [v3.9.29] - 2026-09-13
- **Усунення хибного статусу "Графік невідомий" при увімкненому світлі (#178) (Cross-Source Tomorrow Schedule Fallback & Accurate Outage Status):** Виправлено проблему, коли наявність світла супроводжувалася статусом «Графік невідомий» через очікування розкладу на завтра в обраному джерелі (YASNO). Впроваджено крос-джерельний fallback на розклад наступного дня (DTEK/GitHub) у `get_schedule_context()` та `get_today_schedule_text()`. При активному світлі та відсутності планових відключень до кінця доби система гарантовано відображає «Відключення не плануються». / Fixed false "Schedule unknown" when power is on by adding cross-source tomorrow schedule fallback and reporting no outages scheduled.

## [v3.9.28] - 2026-09-13
- **Усунення залипання жовтої тривоги через тимчасові загрози БПЛА (#176) (Transient UAV Alert Expiration & Finished State Filter):** Виправлено проблему залипання жовтої тривоги (`ALERT_TYPE_YELLOW`), спричинену збереженням застарілих повідомлень про загрозу БПЛА (`at: 3`) у скрейпленому фіді eTryvoga без мітки відбою. Додано ігнорування завершених записів (наявність поля `f`), встановлено TTL 20 хвилин для тимчасових оперативних попереджень (при збереженні 12 годин для офіційних наказів про тривогу), та додано крос-перевірку через JAAM для миттєвого пріоритету червоної тривоги. / Resolved stuck yellow alert by filtering finished alerts, introducing a 20-minute TTL for transient UAV warnings, and cross-checking JAAM sirens.

## [v3.9.27] - 2026-09-12
- **Повне глушіння сповіщень у тихому режимі (Quiet Mode Air Raid Alert Suppression):** Повністю пригнічено всі сповіщення про повітряні тривоги та реактивні відключення світла в Telegram при активному Режимі Спокою (`quiet_status == "quiet"` або `quiet_mode == "forced_on"`). / Suppressed all Telegram air raid alerts and outage notifications in Quiet Mode.
- **Виправлення збереження налаштувань в адмінці (Admin Config Save Resiliency):** Усунено помилку валідації HTTP 422 завдяки підтримці пласких та вкладених JSON-пейлоадів у `AdminConfigRequest` (`get_app_config()`). / Resolved HTTP 422 validation errors on saving settings in admin panel.
- **Гігієна маскованих токенів (Masked Token Hygiene):** Запобігли випадковому перезапису чинних секретних токенів маскованими рядками (`*` / `...`). / Prevented masked placeholder strings from overwriting real secrets.

## [v3.9.26] - 2026-09-11
- **Мінімалістичні семантичні іконки (Minimal Semantic Icons):** Уніфіковано семантичні іконки в дашборді та Telegram (`💡` світло є, `⚡️` світла немає, `🟡` warning, `🔴` critical, `🟢` clear) з автоматичною міграцією legacy-конфігурацій. / Simplified semantic icons across dashboard and Telegram with automated migration.

## [v3.9.25] - 2026-09-11
- **Захищена картка входу до адмінки (Dedicated Secure Admin Login Card):** Впроваджено мобільну картку авторизації з підтримкою темної/світлої тем, збереженням токена в `sessionStorage` та автентифікацією через заголовок `X-Admin-Token` / `Bearer`. / Implemented mobile-first admin login card with sessionStorage and header-based authentication.
- **Гігієна секретів та URL (URL & Secret Hygiene):** Токен видалено з виводу в консоль на першому запуску (друкується лише sha256-відбиток) та з тіла відповіді `/api/admin/data`; додано миттєве очищення параметрів `?t=` та `#t=` з адресного рядка через `history.replaceState`. / Purged raw token from console logs and API payload; added immediate URL sanitization via history.replaceState.

## [v3.9.24] - 2026-09-11
- **Транзакційний гейт доставки (Delivery Persistence Transaction Gate):** Додано блокування файлів стану доставки через `fcntl.flock` для надійної синхронізації між веб-додатком та фоновим воркером. / Added file-based locking for delivery state synchronization.
- **Гранулярні тривалості тривог (Granular Air Raid Alert Durations):** Впроваджено незалежні мітки часу для кожного рівня тривоги (`alert_start_times`) та коректне сповіщення про відбій кількох загроз. / Added per-level alert durations and multi-threat clear notifications.
- **Стейт-машина при старті сервісу (Startup Reconciliation State Machine):** Впроваджено 180-секундний поріг при перезапуску для запобігання хибним сповіщенням про відключення/відновлення живлення. / Added 180s startup threshold preventing false outage or restoration alerts.

## [v3.9.23] - 2026-09-11
- **Безпека ланцюга постачання та CI гейт (Supply-Chain Hardening & CI Security Gate):** Впроваджено збірку та сканування кандидатного образу PR локально (`power-safety-ua:ci-${{ github.sha }}`) за допомогою Trivy замість сканування попереднього релізу. Додано жорсткий гейт зупинки (`exit-code: 1`) при виявленні невиправлених вразливостей категорій HIGH або CRITICAL. / Hardened CI with candidate image scanning and a blocking vulnerability fail-gate on HIGH/CRITICAL CVEs.
- **Іммутабельність та атестація релізів (SBOM, SLSA Provenance & Immutable Digest):** Додано генерацію та прикріплення SPDX JSON SBOM як релізного артефакту, увімкнено SLSA provenance та сканування точного іммутабельного хешу образу (`webyhomelab/power-safety-ua@sha256:...`) при публікації. / Added SPDX SBOM release asset upload, SLSA provenance attestation, and exact release digest scanning.
- **Параметризація образу в Compose (Immutable Compose Image Parameter):** Уніфіковано `docker-compose.yml` з підтримкою змінної `${POWER_SAFETY_IMAGE:-webyhomelab/power-safety-ua:latest}` для детермінованого закріплення digest на STAGING та PRODUCTION. / Parameterized docker-compose services with POWER_SAFETY_IMAGE for deterministic pinning.

## [v3.9.22] - 2026-09-11
- **Доставка графічних звітів у Telegram (Telegram Graphic Report Delivery Hotfix):** Відновлено доставку фінальних щоденних та запланованих щопонеділкових тижневих графічних звітів при активному Режимі Спокою (Quiet Mode). Додано явні конфігураційні перемикачі `telegram_daily_reports` та `telegram_weekly_reports` (типово `true`). / Restored scheduled daily final and weekly graphic report delivery in Telegram even during Quiet Mode.
- **Транзакційність та стійкість відправки (Transactional Delivery & Retries):** Усунено передчасне видалення старих звітів до підтвердження прийому нових фото від Telegram API. Впроваджено обмежені повторні спроби (bounded retries), обробку 429 rate limits, 5xx помилок та безпечне логування без токенів. / Made report replacement transactional and hardened Telegram transport with bounded retries and 429 backoff.
- **Персистентний delivery state та захист від дублікатів (Deduplication & Retry Windows):** Додано файл стану доставки `data/report_delivery_state.json` та вікна повторних спроб (00:01–00:10 для добового, 00:15–00:25 для тижневого), що запобігає дублюванню при перезапуску воркера. / Added persistent delivery state and bounded retry windows preventing duplicates across worker restarts.

## [v3.9.21] - 2026-09-10
- **Єдина візуальна мова подій (Event & State Visual Identity):** Узгоджено solid Fact, hatched Plan, quiet Clear, explicit Unknown, amber Warning, critical Red і тонку AQI-смугу в daily/weekly reports та live dashboard. / Unified the event grammar across reports and the live dashboard.
- **Сумісність:** Збережено filenames звітів, legacy report statistics, Telegram overrides, PWA behavior і storage/API contracts; додано лише availability metadata для явного Unknown. / Preserved report filenames, legacy statistics, Telegram overrides, PWA behavior, and storage/API compatibility.

## [v3.9.20] - 2026-09-09
- **Класифікація загрози БПЛА як жовтого рівня (Drone Threats Yellow Level Classification):** Виправлено класифікацію загроз: маркери БПЛА (`"бпла"`, `"дрон"`, `"шахед"`) тепер відносяться до жовтого рівня попередження (`ALERT_TYPE_YELLOW`), а не до червоного. Усунено конфлікт, коли одночасне надходження запису загрози БПЛА та жовтого рівня тривоги помилково підвищувало загальний статус міста до червоного рівня. / Reclassified drone threats as yellow warning level instead of red, eliminating false red alerts when yellow UAV warnings are active.
- **Регресійні тести:** Додано перевірки для автономних та комбінованих повідомлень про загрозу БПЛА. / Added regression test coverage for UAV alert levels.

## [v3.9.19] - 2026-09-09
- **Ізоляція тривог для м. Київ (Kyiv City Alerts Isolation):** Забезпечено сувору ізоляцію моніторингу та сповіщень виключно для міста Київ (`UID 31`, `м. Київ`). Тривоги, що лунають лише по Київській області, більше не викликають статус тривоги на дашборді та не надсилають сповіщень до Telegram. / Strictly isolated air raid alerts, threat levels, and Telegram notifications to Kyiv city only, completely ignoring alerts in Kyiv Oblast.
- **Оновлення крос-валідації JAAM:** Перевірка через JAAM API тепер запитує виключно статус міста Київ (`is_alert_city`). / JAAM cross-checks now strictly evaluate Kyiv city status.
- **Регресійні тести:** Додано комплексний набір тестів, що гарантує відсутність хибних спрацьовувань при тривогах в області. / Added regression test suite ensuring alerts in Kyiv Oblast do not trigger active state or notifications.

## [v3.9.18] - 2026-09-09
- **Фільтрація завислих тривог (Stale Alerts Filter):** Виправлено зависання тривоги в Києві через старі неактуальні записи (>12 год) у сторонньому типізованому фіді `v3/etryvoga`. Додано фільтрацію застарілих записів за часом. / Fixed stale/ghost Kyiv air raid alerts caused by orphaned records in third-party typed feed, adding a freshness filter.
- **Підтримка ключів JAAM:** Виправлено розпізнавання ключів `"Київ"` та `"м. Київ"` в API JAAM, що забезпечує точне відстеження офіційних тривог та відбоїв. / Normalized Kyiv keys in JAAM integration to accurately detect official DSNS/AFU alerts and all-clear statuses.
- **Крос-валідація джерел:** Додано швидку перевірку через JAAM у разі відсутності тривоги в типізованому фіді, що запобігає запізненню сповіщень. / Added rapid cross-check with JAAM when typed feed is clear to prevent delayed notifications.
- **Санітизація тривалості тривоги:** Вилучено некоректний розрахунок багатоденної тривалості (>12 год) при відбої застарілих станів у Telegram. / Sanitized anomalous alert duration calculation in Telegram notifications for stale states.
- **Патч безпеки контейнера (Trivy Security):** Оновлено `setuptools>=84.0.0` та `msgpack>=1.2.2` у `Dockerfile` та `requirements.txt` для усунення вразливостей Trivy (CVE-2025-47273, CVE-2026-59890, GHSA-6v7p-g79w-8964). / Patched Trivy container vulnerabilities by upgrading setuptools and msgpack.
- **Синхронізація документації (Docs Drift Elimination):** Оновлено `README.md` та `README_ENG.md` (архітектура тривог, джерела, дзвіночок 🔕 ➔ 🔔, перемикач мов UA/EN, SQLite WAL, Prometheus). Синхронізовано таблиці версій у `SECURITY.md`. / Updated READMEs and security policies to eliminate documentation drift.

## [v3.9.17] - 2026-09-09
- **Значок сповіщень (Bell UI):** Виправлено збій інсталяції Service Worker через відсутній ресурс, що блокувало оновлення значка 🔕 ➔ 🔔. Додано миттєвий відгук UI та захист таймаутом для фонової підписки. / Fixed Service Worker installation failure caused by missing asset, enabling immediate notification bell UI feedback and timeout-protected subscriptions.
- **Перемикач мов (Language switcher):** Значок тепер показує назву наступної мови (EN при активній українській, UA при англійській) з локалізованими підказками. / Language toggle button now shows the next language action (EN when in Ukrainian, UA when in English).
- **Стійкість Service Worker:** Ізольовано завантаження кешу кожного окремого ресурсу. / Made Service Worker cache installation resilient against individual asset errors.

## [v3.9.16] - 2026-09-09
- **Резервні джерела тривог:** Виправлено обробку статусу "відбій" у резервних API (JAAM та Ubilling), щоб відбій коректно фіксувався при недоступності Alerts.in.ua. / Fixed clear alert handling in fallback APIs (JAAM/Ubilling) when primary Alerts.in.ua is unreachable.
- **Сповіщення при переході Red -> Yellow:** Замінено помилковий тривожний банер на коректне повідомлення про відбій червоного рівня українською мовою з нагадуванням про активний жовтий рівень. / Replaced alarming start banner on Red -> Yellow transition with clear notification in Ukrainian.
- **Очищення таймера тривоги:** Скидання застарілого `alert_start_time` при відбої тривоги. / Reset stale alert start timestamp upon alert clearance.

## [v3.9.15] - 2026-09-08
- **Пріоритет red:** Червона смужка тепер рендериться поверх жовтої при перекритті рівнів у денному/тижневому графіку. / Red intervals render above yellow on overlap in daily/weekly charts.

## [v3.9.14] - 2026-09-08
- **Самовідновлення історії:** Якщо live-стан містить red/yellow, а typed-подія відсутня в історії, вона автоматично записується й оновлює графіки. / If live red/yellow state is missing from typed history, the event is recorded and reports are refreshed.

## [v3.9.13] - 2026-09-08
- **Синхронізація рівня:** Typed red transitions більше не блокуються старими безтиповими подіями; карточка та денний/тижневий графік узгоджуються. / Typed red transitions are no longer suppressed by legacy untyped events; card and daily/weekly history stay aligned.

## [v3.9.12] - 2026-09-08
- **Смужки тривог:** Відновлено повну висоту й ширину смужок денного/тижневого звіту, прибрано штучний внутрішній поділ і проміжки. / Restored full-height and full-width daily/weekly alert strips and removed artificial gaps.

## [v3.9.11] - 2026-09-08
- **Рівні тривог:** Жовтий попереджувальний і червоний критичний рівні відображаються окремими кольорами на денних/тижневих графіках та в карточці дашборда. / Yellow warning and red immediate-danger levels render separately in daily/weekly charts and the dashboard card.
- **Telegram:** Рівень додано до миттєвих, щоденних підсумкових і тижневих повідомлень. / Alert levels are included in immediate, daily summary, and weekly Telegram messages.

## [v3.6.1] - 2026-06-10
- **Web Push Notifications:** Підтримка веб-пуш сповіщень через VAPID. / Web Push notification support via VAPID.
- **Годинні AQI стовпчики:** 24 стовпчиків AQI на дашборді. / 24 hourly AQI columns on dashboard.
- **Погодні метрики:** 12 годинних стовпчиків для температури та вологості. / 12 hourly columns for temperature and humidity.
- **5-хвилинні інтервали:** Оптимізовано частоту опитування API до 5 хвилин. / API poll frequency optimized to 5 minutes.

## [v3.6.0] - 2026-06-05
- **Ребрендінг:** Повне перейменування з Flash Monitor Kyiv на Power-Safety-UA. / Full rebranding from Flash Monitor Kyiv to Power-Safety-UA.
- **SEO Metadata:** Оновлено мета-теги та шаблони для нового бренду. / Updated meta tags and templates for new brand.
- **Docker Hub:** Новий образ `webyhomelab/power-safety-ua`. / New Docker Hub image.

## [v3.5.8] - 2026-06-05
- **Локалізація графіків:** Matplotlib звіти адаптовані для двомовності. / Localized daily matplotlib report charts.

## [v3.5.7] - 2026-06-03
- **Захист вводу Admin UI:** Захист полів від авто-оновлення через `document.activeElement`. / Admin UI input protection from auto-refresh.
- **Оптимізація рефрешу:** Зменшено частоту оновлення адмін-панелі. / Slowed down admin UI refresh rate.

## [v3.5.6] - 2026-06-03
- **Фікс збереження конфігу:** Виправлено баг при збереженні конфігурації з адмін-панелі. / Fixed config save bug from admin panel.

## [v3.5.5] - 2026-06-03
- **Синхронізація звітів:** Мінімізовано розрив між полосами в щоденному звіті, синхронізовано тривоги/факт/AQI. / Minimized gap in daily report, synchronized alerts/fact/aqi.

## [v3.5.4] - 2026-06-03
- **10-хвилинні інтервали:** Синхронізація полос звіту до 10-хвилинних інтервалів. / Synchronized report bars to 10-minute intervals.

## [v3.5.3] - 2026-06-03
- **Тижневий AQI фікс:** Фільтрація майбутніх годин AQI в тижневому звіті. / Filter future AQI hours in weekly report.

## [v3.5.2] - 2026-06-03
- **Оптимізація графіків:** Покращено макет щоденного звіту (висота полос, Y-позиції). / Optimized daily report chart layout.

## [v3.5.0] - 2026-06-02
- **Admin Panel:** Glassmorphism веб-інтерфейс для керування системою. / Glassmorphism web interface for system management.
- **Асинхронний кеш:** Новий async caching, що усуває дедлоки. / New async caching eliminating deadlocks.
- **Безпека Zero-Trust:** Захист від LFI (Path Traversal). / LFI (Path Traversal) protection.
- **Healthcheck:** Python-based healthcheck замість curl. / Python-based healthcheck instead of curl.
- **PORT_BINDING:** Гнучке налаштування прив'язки порту через .env. / Flexible port binding via .env.

## [v3.4.10 - v3.4.13] - 2026-05-20
- **CVE Mitigation:** Серія виправлень безпеки Docker-образу (bookworm, purge krb5/tar, pip upgrade). / Docker image security hardening series.

## [v3.4.8 - v3.4.9] - 2026-05-08
- **Кольори тривог:** Виправлено кольори смужок повітряної тривоги на графіках. / Fixed air alert bar colors on charts.
- **Atomic Locks:** Атомарне блокування для генерації звітів. / Atomic locks for report generation.

## [v3.4.4] - 2026-04-23
- **Security:** Оновлено python-dotenv до 1.2.2 (GHSA-mf9w-mj56-hr94). / Updated python-dotenv to fix security advisory.

## [v3.4.0] - 2026-04-22
- **Hardened Release:** Безпека + стабільність + ізоляція середовищ. / Security + stability + environment isolation.
- **Classic branch deprecated:** Bare-metal деплой переведено на Docker. / Bare-metal deployment migrated to Docker.

## [v3.3.6] - 2026-04-07
- **QA & Test Coverage:** Суттєво розширено базу тестів (з 9 до 37). / Significantly expanded test coverage.
- **Анти-спам та Стабільність:** Виправлено баг "холодного старту". / Fixed "cold start" bug.
- **Оптимізація Telegram API:** Інтелектуальна обробка "message is not modified". / Intelligent handling of Telegram errors.
- **Redirect Тестів:** Сповіщення під час "pytest" перенаправлені в приватний чат адміністратора. / Redirected test notifications to admin chat.

## [v3.3.5] - 2026-04-06
- **Дедуплікація Звітів:** Усунуто стан гонитви (race condition). / Resolved race condition.
- **Механізм Блокування:** Впроваджено файлові блокування ".lock" (cooldown 15s). / Added file locking mechanism.
- **Оптимізація Ресурсів:** Поділ логіки генерації щоденних та тижневих звітів. / Optimized report generation.

## [v3.3.4] - 2026-04-05
- **Manual Override Bypass:** Виправлено поведінку ручних команд. / Fixed manual override behavior.
- **Safety Net UI Persistence:** Збільшено таймаут кнопок адмін-панелі до 180 секунд. / Increased admin panel button timeout.
- **Smart Source Logic:** Виправлено відображення джерел на дашборді. / Fixed dashboard source label logic.

## [v3.3.3] - 2026-04-04
- **Smart Anti-Spam:** Розумне дублювання графіків у Telegram. / Implemented smart anti-spam for reports.
- **Data Access Layer:** Атомарні операції з JSON-базами (SafeStateContextAsync). / Atomic operations for JSON database.
- **Notification Service:** Резильєнтний клієнт Telegram. / Resilient Telegram client.
- **Modular State Machine:** Повна асинхронність моніторингу. / Fully asynchronous monitoring.

## [v3.2.0 - v3.3.2]
- Міграція на FastAPI, впровадження Pydantic-моделей, асинхронне I/O, Web Admin Panel (Glassmorphism), інфраструктурні зміни. / Migration to FastAPI, async I/O, Glassmorphism Web UI.
