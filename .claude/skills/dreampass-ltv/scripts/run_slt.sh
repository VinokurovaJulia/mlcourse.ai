#!/usr/bin/env bash
# Готовая обёртка для выгрузки SLT (Sales Floor) из Looker.
# Запуск:  ./run_slt.sh
# Скрипт спросит только период (либо измените даты ниже).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# --- параметры выгрузки (правьте здесь) ---
URL="https://<LOOKER_HOST>/explore/<MODEL>/<EXPLORE>?qid=<QID>"
DATE_FIELD="sales_floor.order_date"        # ← поменяйте, если в SLT-explore поле даты называется иначе
DATE_FROM="${DATE_FROM:-2025-04-01}"
DATE_TO="${DATE_TO:-2026-04-30}"
CHUNK_PERIOD="${CHUNK_PERIOD:-month}"      # day | week | month
OUTPUT="${OUTPUT:-./slt_chunks}"

# Если запущено без аргументов и DATE_FROM/DATE_TO не в env — спросим
if [[ -z "${1:-}" ]] && [[ -z "${DATE_FROM_SET:-}" ]]; then
  read -p "Дата начала [$DATE_FROM]: " inp && DATE_FROM="${inp:-$DATE_FROM}"
  read -p "Дата конца   [$DATE_TO]: "   inp && DATE_TO="${inp:-$DATE_TO}"
  read -p "Шаг чанка    [$CHUNK_PERIOD]: " inp && CHUNK_PERIOD="${inp:-$CHUNK_PERIOD}"
fi

echo "=== SLT export ==="
echo "URL:        $URL"
echo "Date field: $DATE_FIELD"
echo "Period:     $DATE_FROM .. $DATE_TO  (step: $CHUNK_PERIOD)"
echo "Output:     $OUTPUT"
echo

python3 "$SCRIPT_DIR/playwright_looker_export.py" \
  --url "$URL" \
  --date-field "$DATE_FIELD" \
  --date-from "$DATE_FROM" \
  --date-to "$DATE_TO" \
  --chunk-period "$CHUNK_PERIOD" \
  --output "$OUTPUT"
