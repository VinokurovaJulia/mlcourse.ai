#!/usr/bin/env python3
"""Чанковая выгрузка из Looker Explore через Playwright UI (по периодам).

Спрашивает у пользователя URL и диапазон дат (если не переданы флагами),
нарезает диапазон на под-периоды (день / неделя / месяц), и для каждого
скачивает CSV с лимитом 500k строк (custom limit в gear-menu).

Подход:
1. Persistent Chromium-профиль в --profile-dir (по умолчанию
   ~/.looker_playwright_profile) — куки/SSO сохраняются между запусками.
   Первый запуск: --no-headless, чтобы пройти логин руками.
2. На каждый под-период:
   - в URL добавляется фильтр f[<date-field>]=YYYY-MM-DD to YYYY-MM-DD
     и параметр &limit=500000;
   - открывается Explore, ждём загрузки таблицы;
   - gear-menu → Download → CSV → custom limit 500000 → Download;
   - файл chunk_NNN_YYYY-MM-DD_YYYY-MM-DD.csv в --output.
3. Если в чанке оказалось ровно 500k строк — печатается предупреждение
   (возможно усечение, нужен более мелкий --chunk-period).

Установка:
    pip install playwright
    playwright install chromium

Переменные окружения (только для первого логина или после истечения сессии):
    LOOKER_USER, LOOKER_PASS

Интерактивный запуск:
    python playwright_looker_export.py
    # дальше скрипт спросит URL и даты

Скриптовый запуск:
    python playwright_looker_export.py \\
        --url "https://<LOOKER_HOST>/explore/.../?qid=..." \\
        --date-field "sales_floor.order_date" \\
        --date-from 2025-04-01 --date-to 2026-04-30 \\
        --chunk-period month
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

from playwright.async_api import (
    Download,
    Page,
    Playwright,
    TimeoutError as PWTimeout,
    async_playwright,
)

# --- Селекторы Looker UI (правьте здесь при смене версии) ---
SEL_GEAR_MENU = "button[aria-label*='Actions' i], button[aria-label*='gear' i], button[aria-label*='Explore actions' i]"
SEL_DOWNLOAD_MENUITEM = re.compile(r"^download$", re.I)
SEL_CSV_OPTION = re.compile(r"^csv$", re.I)
SEL_CUSTOM_LIMIT_RADIO = re.compile(r"custom.*(limit|rows)", re.I)
SEL_LIMIT_INPUT = "input[type='number'], input[aria-label*='limit' i]"
SEL_FINAL_DOWNLOAD_BTN = re.compile(r"^(open in browser|download)$", re.I)
SEL_SPINNER = "[class*='spinner' i], [class*='Spinner' i], [data-test='loading-indicator']"

CHUNK_SIZE = 500_000


def prompt(message: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    val = input(f"{message}{suffix}: ").strip()
    return val or (default or "")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Looker date-chunked CSV export")
    p.add_argument("--url", default=None, help="Looker Explore URL с qid (если не задан — спросим)")
    p.add_argument("--date-field", default=None, help="Поле даты в Looker, напр. sales_floor.order_date")
    p.add_argument("--date-from", default=None, help="Начало периода YYYY-MM-DD")
    p.add_argument("--date-to", default=None, help="Конец периода YYYY-MM-DD (включительно)")
    p.add_argument("--chunk-period", default=None, choices=["day", "week", "month"],
                   help="Шаг чанка (default: спросим, рекомендуется month)")
    p.add_argument("--chunk-size", type=int, default=CHUNK_SIZE,
                   help=f"Лимит строк на чанк (default {CHUNK_SIZE})")
    p.add_argument("--output", type=Path, default=Path("./looker_chunks"))
    p.add_argument("--profile-dir", type=Path,
                   default=Path("~/.looker_playwright_profile").expanduser(),
                   help="Persistent Chromium profile dir (default ~/.looker_playwright_profile)")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--slow-mo", type=int, default=0)
    p.add_argument("--row-load-timeout", type=int, default=120_000)
    p.add_argument("--download-timeout", type=int, default=600_000)
    return p.parse_args()


def fill_interactive(args: argparse.Namespace) -> argparse.Namespace:
    """Дотащить недостающие аргументы через input()."""
    if not args.url:
        args.url = prompt("Looker URL (стр. с qid)")
    if not args.date_field:
        args.date_field = prompt("Поле даты в Looker", "sales_floor.order_date")
    if not args.date_from:
        args.date_from = prompt("Дата начала YYYY-MM-DD")
    if not args.date_to:
        args.date_to = prompt("Дата конца YYYY-MM-DD (включительно)")
    if not args.chunk_period:
        args.chunk_period = prompt("Шаг чанка [day/week/month]", "month")
    for k in ("url", "date_field", "date_from", "date_to", "chunk_period"):
        if not getattr(args, k):
            sys.exit(f"Не указано: --{k.replace('_', '-')}")
    return args


def parse_date(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError:
        sys.exit(f"Некорректная дата: {s!r}, ожидается YYYY-MM-DD")


def next_period_start(d: date, step: str) -> date:
    if step == "day":
        return d + timedelta(days=1)
    if step == "week":
        return d + timedelta(days=7)
    if step == "month":
        year = d.year + (d.month // 12)
        month = (d.month % 12) + 1
        return date(year, month, 1)
    raise ValueError(step)


def iter_chunks(d_from: date, d_to: date, step: str) -> list[tuple[date, date]]:
    """Список [(start, end_inclusive), ...] разбитый по step."""
    chunks: list[tuple[date, date]] = []
    cur = d_from
    while cur <= d_to:
        nxt = next_period_start(cur, step)
        end_incl = min(nxt - timedelta(days=1), d_to)
        chunks.append((cur, end_incl))
        cur = nxt
    return chunks


def build_chunk_url(base_url: str, date_field: str, start: date,
                    end_inclusive: date, limit: int) -> str:
    """Добавить в URL фильтр по дате и row limit.

    Looker принимает фильтры дат в виде `YYYY-MM-DD to YYYY-MM-DD`
    (полуоткрытый интервал в формулировке Looker — поэтому передаём
    [start; end+1day) для inclusive-end).
    """
    parsed = urlparse(base_url)
    end_exclusive = end_inclusive + timedelta(days=1)
    filter_value = f"{start.isoformat()} to {end_exclusive.isoformat()}"
    extra = f"f[{quote(date_field, safe='.')}]={quote(filter_value)}&limit={limit}"
    sep = "&" if parsed.query else ""
    new_query = f"{parsed.query}{sep}{extra}"
    return urlunparse(parsed._replace(query=new_query))


async def login(page: Page, host: str) -> None:
    user = os.environ.get("LOOKER_USER")
    pwd = os.environ.get("LOOKER_PASS")
    if not user or not pwd:
        # interactive login: пользователь сам зальётся в открытом окне
        print("LOOKER_USER/PASS не заданы — залогиньтесь в окне Chromium вручную, "
              "затем нажмите Enter здесь, чтобы продолжить.")
        input()
        return
    await page.goto(f"{host}/login", wait_until="domcontentloaded")
    await page.fill("input[name='email'], input[type='email']", user)
    await page.fill("input[name='password'], input[type='password']", pwd)
    await page.click("input[type='submit'], button[type='submit']")
    await page.wait_for_load_state("networkidle")


async def wait_for_table(page: Page, timeout_ms: int) -> None:
    try:
        await page.wait_for_selector(SEL_SPINNER, state="detached", timeout=timeout_ms)
    except PWTimeout:
        pass
    await page.wait_for_load_state("networkidle", timeout=timeout_ms)


async def download_chunk(page: Page, chunk_size: int, out_path: Path,
                         download_timeout_ms: int) -> None:
    await page.locator(SEL_GEAR_MENU).first.click()
    await page.get_by_role("menuitem", name=SEL_DOWNLOAD_MENUITEM).click()
    try:
        await page.get_by_role("radio", name=SEL_CSV_OPTION).click(timeout=5000)
    except PWTimeout:
        await page.get_by_text(SEL_CSV_OPTION, exact=False).first.click()
    try:
        await page.get_by_role("radio", name=SEL_CUSTOM_LIMIT_RADIO).click(timeout=5000)
    except PWTimeout:
        await page.get_by_text(re.compile("custom", re.I)).first.click()
    await page.locator(SEL_LIMIT_INPUT).first.fill(str(chunk_size))
    async with page.expect_download(timeout=download_timeout_ms) as dl_info:
        await page.get_by_role("button", name=SEL_FINAL_DOWNLOAD_BTN).click()
    download: Download = await dl_info.value
    await download.save_as(out_path)


def count_rows(path: Path) -> int:
    with path.open("rb") as f:
        return sum(1 for _ in f) - 1  # минус header


async def run(args: argparse.Namespace) -> None:
    args.output.mkdir(parents=True, exist_ok=True)
    host = "{0.scheme}://{0.netloc}".format(urlparse(args.url))

    d_from, d_to = parse_date(args.date_from), parse_date(args.date_to)
    if d_to < d_from:
        sys.exit("--date-to раньше --date-from")
    chunks = iter_chunks(d_from, d_to, args.chunk_period)
    print(f"диапазон {d_from} — {d_to}, шаг {args.chunk_period}: {len(chunks)} чанк(ов)")

    profile_dir = args.profile_dir
    profile_dir.mkdir(parents=True, exist_ok=True)
    profile_existed = any(profile_dir.iterdir())
    print(f"профиль: {profile_dir} ({'переиспользуем' if profile_existed else 'создаём новый'})")

    async with async_playwright() as p:  # type: Playwright
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=args.headless,
            slow_mo=args.slow_mo,
            accept_downloads=True,
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        await page.goto(host, wait_until="domcontentloaded")
        await page.wait_for_load_state("networkidle", timeout=30_000)
        if "/login" in page.url or "/auth" in page.url:
            print("сессия не активна → логинимся")
            await login(page, host)
        else:
            print("сессия активна")

        for i, (start, end_incl) in enumerate(chunks):
            out_file = args.output / f"chunk_{i:03d}_{start}_{end_incl}.csv"
            url = build_chunk_url(args.url, args.date_field, start, end_incl, args.chunk_size)
            print(f"[{i:03d}/{len(chunks)}] {start}..{end_incl}  →  {out_file.name}")

            await page.goto(url, wait_until="domcontentloaded")
            await wait_for_table(page, args.row_load_timeout)
            try:
                await download_chunk(page, args.chunk_size, out_file, args.download_timeout)
                rows = count_rows(out_file)
                size_mb = out_file.stat().st_size / 1024 / 1024
                marker = "  ⚠ возможно усечение, уменьшите --chunk-period" \
                    if rows >= args.chunk_size else ""
                print(f"        ok, {rows} строк, {size_mb:.1f} MB{marker}")
            except Exception as exc:
                print(f"        FAIL: {exc}", file=sys.stderr)
                await page.screenshot(path=str(args.output / f"chunk_{i:03d}_FAIL.png"),
                                      full_page=True)
                raise

        await ctx.close()

    print(f"\nГотово. CSV-чанки: {args.output.resolve()}")
    print(f"Профиль сохранён: {profile_dir}")


def main() -> None:
    args = parse_args()
    args = fill_interactive(args)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
