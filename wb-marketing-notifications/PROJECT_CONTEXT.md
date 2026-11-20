# Контекст проекта: /контент_уведомление

Этот подпроект формирует ежемесячный отчёт по проблемам контента WB.

Подробный общий контекст репозитория: `../PROJECT_CONTEXT.md`.

## Назначение

`wb-marketing-notifications` ищет товары WB, у которых есть план продаж или FBO-остаток, но не заполнены важные блоки карточки:

- рекомендации продавца;
- рич-контент;
- видео.

В Пачку отправляется сводка по кабинетам и выгрузка проблемных артикулов.

## Файлы

```text
wb-marketing-notifications/
├── PROJECT_CONTEXT.md
├── README.md
├── package.json
├── package-lock.json
├── send_pachca_report.mjs
└── scripts/
    ├── build-products-content-problems-plan-or-fbo-report.mjs
    └── build-seller-recommendations-suggestions.mjs
```

Связанные файлы:

```text
.github/workflows/wb-marketing-notifications.yml
cloudflare/abcage_notification/src/index.js
cloudflare/wb_marketing_notifications/src/index.js
```

## Запуск

Локальная сборка без отправки:

```bash
cd wb-marketing-notifications
npm ci
node scripts/build-products-content-problems-plan-or-fbo-report.mjs
```

Отправка:

```bash
cd wb-marketing-notifications
npm run send
```

Ручной GitHub Actions запуск в тестовый чат:

```bash
gh workflow run "WB Marketing Content Notifications" \
  --repo abcage35-web/Notifications \
  -f pachca_chat_id=39363429 \
  -f report_run_label="ручной запуск"
```

## Автоматизация

Основное расписание для контент-бота задано в отдельном Worker:

```text
cloudflare/wb_marketing_notifications
0 10 20 * * = каждое 20 число месяца в 13:00 МСК
```

Также общий Worker `cloudflare/abcage_notification` умеет обрабатывать резервную команду:

```text
/контент_уведомление
```

Плановый чат: `39531378`.

GitHub workflow:

```text
.github/workflows/wb-marketing-notifications.yml
```

В workflow включен `concurrency`, чтобы новый запуск отменял предыдущий незавершенный запуск этого же отчета.

## Secrets/env

GitHub Actions:

- `ABCAGE_ANALYZER_TOKEN`
- `PACHCA_TOKEN`
- `PACHCA_CHAT_ID_MARKETING`

Cloudflare Worker:

- `GITHUB_TOKEN`
- `DISPATCH_SECRET`
- `PACHCA_WEBHOOK_SECRET`

Worker var:

- `PACHCA_CHAT_ID=39531378`

## Основной сборщик

Файл:

```text
scripts/build-products-content-problems-plan-or-fbo-report.mjs
```

Он делает:

1. Загружает базовый список товаров из MCP/MySQL.
2. Загружает кабинет/ИП из ABCAGE Analyzer MCP.
3. Загружает CRM ID и ссылки дизайнов из Google Sheets.
4. Читает открытый WB basket `card.json` по каждому артикулу.
5. Фильтрует товары с проблемами контента.
6. Формирует:
   - `Незаполненный контент по Артикулам.md`;
   - `Полный контент по Артикулам.md`;
   - текст сообщения в Пачку с общими итогами и разбивкой по кабинетам.

## Базовый список товаров

Источник: ABCAGE Analyzer MCP.

Таблицы:

- `mp.mp_core__realtime_stocks_data`
- `mp.mp_core__sales_plan`
- `mp.wb_core__card`
- `mp.accounts`

Логика:

```text
stockDate = MAX(date) из realtime_stocks_data для mp='wb'
planMonth = первый день месяца stockDate
```

FBO:

```text
SUM(fbo_real) по WB-артикулу на stockDate
```

План:

```text
SUM(COALESCE(correct_count, planned_count, 0)) по planning_date = planMonth
```

Товар попадает в базовый список, если:

```text
plan_qty > 10
или
FBO > 10
```

## Проверка статусов контента

Источник: открытый WB basket `card.json`.

URL строится так:

```text
https://basket-XX.wbbasket.ru/vol{vol}/part{part}/{nmId}/info/ru/card.json
```

Где:

```text
vol = floor(nmId / 100000)
part = floor(nmId / 1000)
```

Basket host определяется по диапазонам `BASKET_VOL_RANGES`, затем перебираются соседние и все known hosts `01..120`. Успешный host кешируется в `.wb-basket-cache.json`.

Поля:

- `imt_name` или `slug` -> название;
- `subj_name` -> категория;
- `selling.brand_name` -> бренд;
- `has_seller_recommendations` -> наличие рекомендаций продавца;
- `has_rich` -> наличие рич-контента;
- `media.has_video` -> наличие видео.

Проблемы:

```text
Проблема рекомендации: функция доступна кабинету и has_seller_recommendations !== true
Проблема рич: has_rich === 0/false
Проблема видео: media.has_video !== true
```

Кабинет/ИП берется из нашей БД: `mp.wb_core__card.account_id` / `mp.mp_core__realtime_stocks_data.account_id` -> `mp.accounts`.

Доступность рекомендаций берётся из [`config/wb-jam-subscriptions.json`](config/wb-jam-subscriptions.json) по `account_id`. «Продвинутый» и «Премиальный» включают функцию. Для отдельно подключённой опции указывается `"recommendations_option_enabled": true`. При неподтверждённом тарифе, истекшей дате из конфигурации или неоднозначном ID кабинета пропуск рекомендаций не включается в ошибки, а отчёт показывает число таких карточек.

При изменении тарифа, отдельно подключённой опции или истечении подтверждённого периода обновите конфигурацию после сверки в кабинете продавца WB. GitHub Actions читает конфигурацию из ветки запуска отчёта.

Нормализация кабинетов:

```text
ИП Карпачев -> Паша 1
ИП Сытин -> Стас 1
```

## Google Sheets источники

### CRM ID и дизайны

CSV:

```text
https://docs.google.com/spreadsheets/d/1SNvaHyFSHy9I1rT24dDYsbGEIid5lndcdHEMhTXLjG4/export?format=csv&gid=373432525
```

Колонки:

- `A` / index `0` - CRM ID;
- `E` / index `4` - ссылки WB, из них парсится артикул;
- `S` / index `18` - ссылки на дизайн.

Если у одного WB-артикула несколько CRM ID или ссылок дизайна, они собираются списком.

## Markdown: незаполненный и полный контент

Файлы:

```text
Незаполненный контент по Артикулам.md
Полный контент по Артикулам.md
```

Одинаковые колонки:

- `CRM ID`
- `Артикул`
- `Дизайн`
- `Название товара`
- `Бренд`
- `Остаток FBO`
- `Категория`
- `Кабинет`
- `Проблема рекомендации`
- `Проблема рич-контент`
- `Проблема видео`

`Незаполненный контент...` содержит только строки, где хотя бы одна проблема = `да`.

`Полный контент...` содержит весь базовый список, включая строки без проблем.

В оба файла добавляются:

- дата формирования в МСК;
- блок выгрузки со счетчиками;
- примечания с методикой.

## Отдельный расчёт рекомендаций продавца

Скрипт запускается отдельно от ежемесячного отчёта.

Файл:

```text
scripts/build-seller-recommendations-suggestions.mjs
```

Выходы:

```text
Настройки Рекомендаций Продавца.md
seller-recommendations-suggestions.json
```

Источники:

- `mp.mp_core__realtime_stocks_data` - FBO на `stockDate`;
- `mp.mp_core__sales_plan` - план на `planMonth`;
- `mp.wb_core__funnel` - заказы, выручка, открытия карточки за 30 дней;
- `mp.wb_core__card` - название/категория/card/account;
- `mp.accounts` - кабинет.

Период funnel:

```text
ordersTo = stockDate - 1 день
ordersFrom = ordersTo - 29 дней
```

Нормализация кабинетов:

```text
ИП Карпачев -> Паша 1
ИП Сытин -> Стас 1
```

Целевые товары:

```text
нет рекомендаций продавца
и есть кабинет
и есть категория
и есть название
и (planQty > 10 или FBO > 10)
```

Кандидаты:

```text
тот же кабинет
и FBO > 10
и категория релевантна целевой категории
```

Категории связаны через:

- точное совпадение категории;
- прямые правила `DIRECT_CATEGORY_RULES`;
- группы категорий `CATEGORY_GROUPS`;
- похожий первый токен названия категории.

Ранжирование кандидата:

```text
score = categoryAffinity + metricScore
```

`metricScore` учитывает:

- FBO;
- заказы 30д;
- план продаж;
- наличие rich/video у кандидата.

В файл попадает до 6 кандидатов на целевой товар.

## Отправка отчёта в Пачку

`send_pachca_report.mjs` запускает сборку, загружает файл
`Незаполненный контент по Артикулам.md` и отправляет сообщение в чат.
В тексте сообщения указаны дата, фильтр, общее число проблемных карточек
и число проблем каждого типа по отдельным кабинетам. Во вложении есть
артикулы WB, кабинеты и признаки проблем по каждой карточке.

Обе выгрузки сохраняются в артефактах GitHub Actions.
