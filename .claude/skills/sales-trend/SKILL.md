---
name: sales-trend
description: Анализ изменения объёмов продаж по выгрузке (GBO / Looker / любой CSV-XLSX с датой и выручкой). Считает помесячные агрегаты, MoM/YoY-дельты, сравнение двух периодов (например, апрель 2026 vs апрель 2025) и аномалии по z-score. Опционально разбивает по бренду/стране/продукту. Используй для вопросов вида «как изменилась выручка», «что просело», «эффект войны / акции / релиза на продажи».
---

# Sales Trend Analysis

Продолжение пайплайна `dreampass-ltv` + `playwright_looker_export`. Берёт ту же
выгрузку транзакций (с датой + суммой) и отвечает на вопрос «что и как изменилось».

## Что считает

1. **Помесячная агрегация** — revenue / orders / unique_clients / AOV / ARPU по
   каждому месяцу (опционально с разбивкой по `--group-by`, напр. brand/country).
2. **Сравнение двух периодов** (`--baseline YYYY-MM` vs `--current YYYY-MM`) —
   абсолютная дельта, % изменения, кто вырос / упал сильнее всего.
3. **MoM-тренд за trailing N месяцев** — таблица последовательных дельт.
4. **YoY-сравнение** — каждый месяц vs тот же месяц годом ранее.
5. **Аномалии** — месяцы с MoM-приростом за пределами `|z| > --z-threshold`
   (по умолчанию 2.0). Помечается фактом и подсветкой в отчёте.
6. **Markdown-отчёт** с топ-движениями.

## Входные данные

Стандартная схема (имена колонок задаются флагами):

| Логическое имя | Назначение |
|---|---|
| `date` | Дата заказа |
| `revenue` | Сумма заказа |
| `group` (опц.) | Сегмент: бренд / страна / канал / SKU |
| `client_id` (опц.) | Для unique_clients и ARPU |

## Использование

```bash
python scripts/sales_trend.py \
  --input gbo_export.csv \
  --date-col order_dt --revenue-col amount \
  --group-by brand \
  --baseline 2025-04 --current 2026-04 \
  --trailing-months 13 \
  --output ./out
```

Полезные флаги:
- `--client-col customer_id` — добавит unique_clients и ARPU.
- `--group-by brand` — разрезает все таблицы по сегменту.
- `--baseline YYYY-MM --current YYYY-MM` — фокусное сравнение двух месяцев.
- `--z-threshold 2.5` — строгость детектора аномалий.
- `--encoding cp1251 --sep ";"` — для русифицированных CSV из 1С/GBO.

## Что на выходе (`--output`)

- `monthly_revenue.csv` — агрегаты по месяцу × сегменту.
- `period_compare.csv` — baseline vs current, дельты по сегментам.
- `mom_trend.csv` — month-over-month прирост.
- `yoy_compare.csv` — каждый месяц vs −12 мес.
- `anomalies.csv` — месяцы с аномальной динамикой.
- `report.md` — сводка с топ-движениями.

## Зависимости

Те же, что у `dreampass-ltv`: `pandas`, `tabulate`. Установка:
`pip install -r requirements.txt` (либо корневой `requirements.txt` скилла LTV).

## Связь с другими скиллами

Конвейер:
```
playwright_looker_export.py → склейка CSV → sales_trend.py (тренды)
                                        ↘ extract_ltv.py (LTV-когорта)
```
