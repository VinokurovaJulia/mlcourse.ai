#!/usr/bin/env python3
"""Чанковая выгрузка из Looker Explore через Playwright UI.

Логинится в Looker, открывает URL Explore с заданным qid, и итеративно
выгружает CSV-чанки по `--chunk-size` строк, нарезая по `--cursor-field`
(например, sales_floor.id или дата заказа).

Подход:
1. Авторизация через storage_state (если есть) или форму login/password.
2. Для каждого чанка i:
   - открыть base URL с добавленным фильтром по cursor_field:
       f[<cursor_field>]=>=<start>+AND+<<end>
     и параметром limit=<chunk_size>;
   - дождаться загрузки таблицы (исчезновение спиннера);
   - открыть gear-menu → Download → CSV (Results in Table — Custom limit);
   - сохранить файл chunk_<NNN>.csv в --output.
3. После всех чанков можно склеить CSV любым внешним инструментом
   (pandas, csvkit), либо передать в extract_ltv.py.

ВНИМАНИЕ. Скрипт зависит от текущей вёрстки Looker. Селекторы построены
на доступных ролях и aria-labels (наиболее устойчивые), но при смене
версии Looker какие-то локаторы могут потребовать правки — все они
вынесены в константы вверху файла.

Установка:
    pip install playwright
    playwright install chromium

Переменные окружения:
    LOOKER_USER, LOOKER_PASS — креды (либо --storage-state для SSO).

Пример:
    python playwright_looker_export.py \\
        --url "https://<LOOKER_HOST>/explore/<MODEL>/<EXPLORE>?qid=<QID>" \\
        --cursor-field "sales_floor.id" \\
        --cursor-start 0 \\
        --cursor-end 5000000 \\
        --chunk-size 500000 \\
        --output ./looker_chunks
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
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
SEL_RUN_BUTTON = re.compile(r"^run$", re.I)
SEL_GEAR_MENU = "button[aria-label*='Actions' i], button[aria-label*='gear' i], button[aria-label*='Explore actions' i]"
SEL_DOWNLOAD_MENUITEM = re.compile(r"^download$", re.I)
SEL_CSV_OPTION = re.compile(r"^csv$", re.I)
SEL_CUSTOM_LIMIT_RADIO = re.compile(r"custom.*(limit|rows)", re.I)
SEL_LIMIT_INPUT = "input[type='number'], input[aria-label*='limit' i]"
SEL_FINAL_DOWNLOAD_BTN = re.compile(r"^(open in browser|download)$", re.I)
SEL_SPINNER = "[class*='spinner' i], [class*='Spinner' i], [data-test='loading-indicator']"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Looker chunked CSV export via Playwright")
    p.add_argument("--url", required=True, help="Looker Explore URL с qid")
    p.add_argument("--output", type=Path, default=Path("./looker_chunks"))
    p.add_argument("--cursor-field", required=True,
                   help="Поле для нарезки (например, sales_floor.id или sales_floor.created_date)")
    p.add_argument("--cursor-start", type=int, default=0)
    p.add_argument("--cursor-end", type=int, default=5_000_000)
    p.add_argument("--chunk-size", type=int, default=500_000)
    p.add_argument("--storage-state", type=Path, default=None,
                   help="Путь к JSON со state-куками (для SSO/2FA). "
                        "Если не задан — логинимся LOOKER_USER/LOOKER_PASS")
    p.add_argument("--save-storage-state", type=Path, default=None,
                   help="Сохранить storage_state после логина для повторного использования")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--slow-mo", type=int, default=0, help="Мс задержки между действиями (для отладки)")
    p.add_argument("--row-load-timeout", type=int, default=120_000,
                   help="Таймаут ожидания загрузки таблицы (мс)")
    p.add_argument("--download-timeout", type=int, default=600_000,
                   help="Таймаут ожидания файла CSV (мс)")
    return p.parse_args()


def build_chunk_url(base_url: str, cursor_field: str, start: int, end: int, limit: int) -> str:
    """Дописать в URL фильтр по диапазону cursor_field и row limit.

    Looker принимает фильтры в виде ?f[<field>]=>=<v>+AND+<<v> и параметр &limit=N
    у Explore-URL. Если уже есть qid, добавление f[] обычно
    переопределяет соответствующий фильтр в qid (без потери остальных полей).
    """
    parsed = urlparse(base_url)
    extra = (
        f"f[{quote(cursor_field, safe='.')}]={quote(f'>={start} AND <{end}')}"
        f"&limit={limit}"
    )
    sep = "&" if parsed.query else ""
    new_query = f"{parsed.query}{sep}{extra}"
    return urlunparse(parsed._replace(query=new_query))


async def login(page: Page, host: str) -> None:
    user = os.environ.get("LOOKER_USER")
    pwd = os.environ.get("LOOKER_PASS")
    if not user or not pwd:
        sys.exit("Не заданы LOOKER_USER / LOOKER_PASS и нет --storage-state")

    await page.goto(f"{host}/login", wait_until="domcontentloaded")
    # Поля логина у Looker имеют имена email/password
    await page.fill("input[name='email'], input[type='email']", user)
    await page.fill("input[name='password'], input[type='password']", pwd)
    await page.click("input[type='submit'], button[type='submit']")
    await page.wait_for_load_state("networkidle")


async def wait_for_table(page: Page, timeout_ms: int) -> None:
    """Дождаться, пока Looker отрисует таблицу результатов."""
    try:
        await page.wait_for_selector(SEL_SPINNER, state="detached", timeout=timeout_ms)
    except PWTimeout:
        pass
    # Доп. эвристика: есть кнопка Run или таблица данных
    await page.wait_for_load_state("networkidle", timeout=timeout_ms)


async def download_chunk(page: Page, chunk_size: int, out_path: Path,
                         download_timeout_ms: int) -> None:
    """Открыть gear-menu → Download → CSV → custom limit → save."""
    await page.locator(SEL_GEAR_MENU).first.click()
    await page.get_by_role("menuitem", name=SEL_DOWNLOAD_MENUITEM).click()

    # Выбрать CSV в модалке Download (radio/tab/select — варианты)
    try:
        await page.get_by_role("radio", name=SEL_CSV_OPTION).click(timeout=5000)
    except PWTimeout:
        await page.get_by_text(SEL_CSV_OPTION, exact=False).first.click()

    # Custom limit
    try:
        await page.get_by_role("radio", name=SEL_CUSTOM_LIMIT_RADIO).click(timeout=5000)
    except PWTimeout:
        await page.get_by_text(re.compile("custom", re.I)).first.click()

    limit_input = page.locator(SEL_LIMIT_INPUT).first
    await limit_input.fill(str(chunk_size))

    async with page.expect_download(timeout=download_timeout_ms) as dl_info:
        await page.get_by_role("button", name=SEL_FINAL_DOWNLOAD_BTN).click()
    download: Download = await dl_info.value
    await download.save_as(out_path)


async def run(args: argparse.Namespace) -> None:
    args.output.mkdir(parents=True, exist_ok=True)
    host = "{0.scheme}://{0.netloc}".format(urlparse(args.url))

    async with async_playwright() as p:  # type: Playwright
        browser = await p.chromium.launch(headless=args.headless, slow_mo=args.slow_mo)
        ctx_kwargs = {"accept_downloads": True}
        if args.storage_state and args.storage_state.exists():
            ctx_kwargs["storage_state"] = str(args.storage_state)
        ctx = await browser.new_context(**ctx_kwargs)
        page = await ctx.new_page()

        if not args.storage_state or not args.storage_state.exists():
            await login(page, host)
            if args.save_storage_state:
                await ctx.storage_state(path=str(args.save_storage_state))
                print(f"storage_state saved → {args.save_storage_state}")

        start = args.cursor_start
        chunk_idx = 0
        while start < args.cursor_end:
            end = min(start + args.chunk_size, args.cursor_end)
            url = build_chunk_url(args.url, args.cursor_field, start, end, args.chunk_size)
            out_file = args.output / f"chunk_{chunk_idx:03d}_{start}-{end}.csv"
            print(f"[{chunk_idx:03d}] {args.cursor_field} ∈ [{start}; {end})  →  {out_file.name}")

            await page.goto(url, wait_until="domcontentloaded")
            await wait_for_table(page, args.row_load_timeout)

            try:
                await download_chunk(page, args.chunk_size, out_file, args.download_timeout)
                size_mb = out_file.stat().st_size / 1024 / 1024
                print(f"        ok, {size_mb:.1f} MB")
            except Exception as exc:
                print(f"        FAIL: {exc}", file=sys.stderr)
                # сохраняем скриншот, чтобы можно было поправить селекторы
                await page.screenshot(path=str(args.output / f"chunk_{chunk_idx:03d}_FAIL.png"),
                                      full_page=True)
                raise

            start = end
            chunk_idx += 1

        await ctx.close()
        await browser.close()

    print(f"\nГотово. CSV-чанки: {args.output.resolve()}")


def main() -> None:
    args = parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
