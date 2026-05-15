# Журнал сессии: DreamPass LTV Analytics

**Ветка:** `claude/dreampass-analytics-ltv-cUKT8`
**Репозиторий:** `VinokurovaJulia/mlcourse.ai`
**Дата:** 2026-05-15

---

## 1. Исходная задача

> «Найди выгрузку из GBO. Запусти аналитику за апрель и расчёт LTV за последние 13 месяцев по клиентам, купившим DreamPass.»

Дополнительно: упаковать решение в переносимый скилл, чтобы можно было передать коллеге / использовать в других сессиях Claude Code.

---

## 2. Что было сделано

### 2.1. Поиск исходных данных
- Просмотрены `~`, `/home/user`, `/home/claude`, `/home/ubuntu`, `Downloads`, `Documents`, `Desktop`.
- Полный поиск по `/` файлов с именами `*gbo*`, `*dreampass*`, `*ltv*`, `*выгрузка*`, а также всех `.csv/.xlsx/.xls/.parquet` вне `data/` mlcourse.ai.
- **Результат:** выгрузки GBO в sandbox-среде нет — Claude Code работает в контейнере с примонтированным репозиторием `mlcourse.ai`, доступа к локальной машине / корпоративным шарам / GBO нет.

### 2.2. Создан скилл `dreampass-ltv`

Расположение: `.claude/skills/dreampass-ltv/`

| Файл | Назначение |
|---|---|
| `SKILL.md` | Метаданные скилла (frontmatter `name`/`description`), ожидаемая схема GBO, инструкция вызова |
| `scripts/extract_ltv.py` | Основной скрипт расчёта (CLI, маппинг колонок флагами) |
| `scripts/_make_fixture.py` | Генератор синтетической выгрузки для тестирования |
| `fixtures/gbo_sample.csv` | Пример формата (1143 строки, 200 клиентов, период 2025-01 — 2026-04) |
| `requirements.txt` | `pandas>=2.0`, `openpyxl>=3.1`, `tabulate>=0.9` |

### 2.3. Логика расчёта

1. **Когорта DreamPass** — клиенты, у которых хотя бы один заказ содержит подстроку из `--product-filter` (по умолчанию `DreamPass`, case-insensitive).
2. **Аналитика отчётного месяца** (`--month YYYY-MM`, по умолчанию текущий) — три сегмента:
   - `all_orders` — весь трафик месяца
   - `dreampass_product_only` — только заказы товара DreamPass
   - `dreampass_cohort_total` — все заказы клиентов когорты
   Метрики: `orders`, `unique_clients`, `revenue`, `aov`, `arpu`.
3. **LTV за trailing-13 месяцев** (`--ltv-months`, окно отсчитывается назад от конца отчётного месяца):
   - per-client: `orders`, `revenue`, `first_order`, `last_order`, `ltv_13m`
   - summary: `clients`, `total_ltv`, `mean_ltv`, `median_ltv`, `p90_ltv`
   - by_month: `revenue`, `orders`, `clients` (для построения кривой)

### 2.4. Артефакты на выходе скрипта

В папке `--output` (по умолчанию `./out`):
- `dreampass_cohort.csv`
- `april_summary.csv`
- `ltv_per_client.csv`
- `ltv_summary.csv`
- `ltv_by_month.csv`
- `report.md` (человекочитаемый отчёт)

### 2.5. Валидация
Скрипт прогнан end-to-end на синтетических данных:
- Когорта: **156** клиентов
- Окно LTV: 2025-04-01 — 2026-04-30 (13 месяцев)
- Mean LTV: ~7 969, median: ~8 087, p90: ~13 136
- Все CSV и `report.md` сгенерированы без ошибок

---

## 3. Коммиты в ветке

```
73c1508  Add dreampass-ltv skill for GBO export analytics
```

5 файлов / +1431 строка. Запушено в `origin/claude/dreampass-analytics-ltv-cUKT8`.

---

## 4. Как запустить на реальной выгрузке GBO

```bash
pip install -r .claude/skills/dreampass-ltv/requirements.txt

python .claude/skills/dreampass-ltv/scripts/extract_ltv.py \
  --input /путь/к/gbo_export.csv \
  --output ./out \
  --month 2026-04 \
  --ltv-months 13 \
  --product-filter "DreamPass" \
  --client-col customer_id \
  --date-col order_dt \
  --revenue-col amount \
  --product-col product_name
```

Поддерживается XLSX (определяется по расширению), кодировка и разделитель CSV настраиваются (`--encoding`, `--sep`).

---

## 5. Открытые вопросы / что не сделано

1. **Реальной выгрузки GBO нет** — расчёт на боевых данных не запущен. Нужен файл (или доступ к источнику: БД / S3 / API GBO).
2. **Скилл `/analyze`** — пользователь упомянул, но в списке доступных скиллов Claude Code его нет (есть: `simplify`, `review`, `security-review`, `init`, `claude-api`, `update-config`, `loop`, `keybindings-help`, `fewer-permission-prompts`, `session-start-hook`). Если есть локальная установка — нужно указать путь / название.
3. **Уточнения по бизнес-логике** не подтверждены:
   - Апрель 2026 или 2025? (по умолчанию в коде — текущий месяц, т.е. 2026-04).
   - `DreamPass` — это точное название SKU, regex или флаг? Сейчас — подстрока (case-insensitive).
   - Формула LTV — сумма выручки на клиента за окно. Если нужна маржа / CAC / discounted CLV — потребуется доработка.
4. **Графики** — пока не строятся. Если нужны PNG/PDF — добавить matplotlib-шаг в скрипт или отдельный ноутбук.

---

## 6. Следующие шаги (рекомендация)

1. Приложить реальную выгрузку GBO → прогнать скрипт → проверить совпадение метрик с другими отчётами.
2. Подтвердить определение DreamPass-когорты и формулу LTV.
3. При необходимости — добавить визуализацию (кривая LTV by_month, гистограмма распределения LTV).
4. Если скилл будет использоваться регулярно — перенести его в `~/.claude/skills/` (user-level) или в общий репозиторий команды.
