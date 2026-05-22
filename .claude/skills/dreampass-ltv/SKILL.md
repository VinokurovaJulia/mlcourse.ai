---
name: dreampass-ltv
description: Расчёт месячной аналитики и LTV за последние 13 месяцев для клиентов, купивших DreamPass, по выгрузке из GBO (или иной CRM/OLTP-системы). Используй, когда пользователь просит посчитать LTV/выручку/частоту покупок по когорте DreamPass за период.
---

# DreamPass LTV & Monthly Analytics

Считает по выгрузке транзакций:
1. Когорту клиентов, купивших `DreamPass` хотя бы один раз.
2. Аналитику за указанный месяц (по умолчанию апрель текущего года): выручка, число заказов, AOV, уникальные покупатели, доля DreamPass.
3. LTV за trailing-13 месяцев (от конца отчётного месяца): сумма выручки на клиента, средний LTV, медиана, p90, кумулятивная кривая.

## Входные данные

CSV или XLSX-выгрузка из GBO. Минимальная схема (имена колонок настраиваются через CLI-флаги):

| Логическое имя | Назначение | Пример колонки в GBO |
|---|---|---|
| `client_id` | ID клиента | `customer_id`, `client`, `user_id` |
| `order_date` | Дата заказа | `dt`, `order_dt`, `created_at` |
| `revenue` | Сумма заказа (нетто) | `amount`, `gmv`, `revenue_rub` |
| `product` | Название/SKU товара | `product_name`, `sku`, `item` |

Опционально: `order_id`, `channel`, `country`.

## Использование

```bash
python scripts/extract_ltv.py \
  --input /path/to/gbo_export.csv \
  --output ./out \
  --month 2026-04 \
  --product-col product_name \
  --product-filter "DreamPass" \
  --client-col customer_id \
  --date-col order_dt \
  --revenue-col amount
```

Флаги:
- `--input` — путь к CSV/XLSX (обязательно).
- `--output` — папка для результатов (по умолчанию `./out`).
- `--month YYYY-MM` — отчётный месяц (по умолчанию текущий).
- `--ltv-months N` — окно LTV в месяцах (по умолчанию 13).
- `--product-filter` — строка/regex для отбора DreamPass-клиентов (по умолчанию `DreamPass`).
- `--*-col` — фактические имена колонок в файле.
- `--encoding`, `--sep` — параметры CSV (utf-8, `,` по умолчанию).

## Что на выходе

В `--output`:
- `april_summary.csv` — агрегаты по отчётному месяцу.
- `dreampass_cohort.csv` — список client_id, дата первой покупки DreamPass.
- `ltv_per_client.csv` — LTV каждого клиента за 13 мес.
- `ltv_summary.csv` — mean / median / p90 / total / N клиентов.
- `ltv_by_month.csv` — выручка когорты по месяцам (для кривой).
- `report.md` — краткий человекочитаемый отчёт.

## Workflow (как вызывать)

1. Уточнить у пользователя путь к выгрузке и имена колонок, если они нестандартные.
2. Запустить `scripts/extract_ltv.py` c нужными флагами.
3. Показать `report.md` и пути к CSV.
4. При необходимости — построить графики (matplotlib) в отдельном Jupyter-ноутбуке.

## Зависимости

`pandas>=2.0`, `openpyxl` (для XLSX), `playwright>=1.40` (для Looker-выгрузки).
Установка: `pip install -r requirements.txt && playwright install chromium`.

## Выгрузка из Looker (опционально)

Скрипт `scripts/playwright_looker_export.py` тянет CSV из Looker Explore
по периодам через UI. Спрашивает URL и диапазон дат интерактивно (либо
принимает флагами), нарезает на под-периоды (день/неделя/месяц) и качает
каждый отдельным CSV-файлом с лимитом 500k строк.

**Интерактивный запуск:**
```bash
python scripts/playwright_looker_export.py
# Looker URL: <вставить ссылку>
# Поле даты в Looker [sales_floor.order_date]:
# Дата начала YYYY-MM-DD: 2025-04-01
# Дата конца YYYY-MM-DD: 2026-04-30
# Шаг чанка [day/week/month] [month]:
```

**Со всеми флагами (для скриптования):**
```bash
python scripts/playwright_looker_export.py \
  --url "https://<LOOKER_HOST>/explore/<MODEL>/<EXPLORE>?qid=<QID>" \
  --date-field "sales_floor.order_date" \
  --date-from 2025-04-01 --date-to 2026-04-30 \
  --chunk-period month \
  --output ./looker_chunks
```

Если в каком-то чанке оказалось ровно 500k строк — печатается предупреждение
«возможно усечение», тогда уменьшите `--chunk-period` (month → week → day).

Затем склеить и подать в `extract_ltv.py` или `sales-trend`:

```bash
head -n1 looker_chunks/chunk_000_*.csv > gbo_export.csv
for f in looker_chunks/chunk_*.csv; do tail -n +2 "$f" >> gbo_export.csv; done
python scripts/extract_ltv.py --input gbo_export.csv --month 2026-04 ...
```

Профиль Chromium (куки + localStorage + SSO-сессия) сохраняется автоматически
в `~/.looker_playwright_profile` — повторно логиниться не нужно. Папку профиля
можно изменить флагом `--profile-dir`. При первом запуске откройте без
`--headless`, чтобы пройти SSO/2FA вручную; дальше уже можно `--headless`.
