#!/usr/bin/env python3
"""Расчёт аналитики DreamPass и LTV за trailing-13 месяцев по выгрузке GBO."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import pandas as pd


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="DreamPass monthly analytics + 13M LTV")
    p.add_argument("--input", required=True, type=Path, help="CSV или XLSX-выгрузка GBO")
    p.add_argument("--output", type=Path, default=Path("./out"), help="Папка для результатов")
    p.add_argument("--month", default=date.today().strftime("%Y-%m"),
                   help="Отчётный месяц YYYY-MM (по умолчанию текущий)")
    p.add_argument("--ltv-months", type=int, default=13, help="Окно LTV в месяцах")
    p.add_argument("--product-filter", default="DreamPass",
                   help="Подстрока для отбора DreamPass-клиентов (case-insensitive)")
    p.add_argument("--client-col", default="client_id")
    p.add_argument("--date-col", default="order_date")
    p.add_argument("--revenue-col", default="revenue")
    p.add_argument("--product-col", default="product")
    p.add_argument("--encoding", default="utf-8")
    p.add_argument("--sep", default=",")
    return p.parse_args()


def load(path: Path, encoding: str, sep: str) -> pd.DataFrame:
    if not path.exists():
        sys.exit(f"Файл не найден: {path}")
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(path)
    return pd.read_csv(path, encoding=encoding, sep=sep)


def normalize(df: pd.DataFrame, args: argparse.Namespace) -> pd.DataFrame:
    required = {args.client_col, args.date_col, args.revenue_col, args.product_col}
    missing = required - set(df.columns)
    if missing:
        sys.exit(f"В файле нет колонок: {sorted(missing)}. Найдены: {list(df.columns)}")

    out = df.rename(columns={
        args.client_col: "client_id",
        args.date_col: "order_date",
        args.revenue_col: "revenue",
        args.product_col: "product",
    }).copy()

    out["order_date"] = pd.to_datetime(out["order_date"], errors="coerce")
    out["revenue"] = pd.to_numeric(out["revenue"], errors="coerce")
    out = out.dropna(subset=["client_id", "order_date", "revenue"])
    out["client_id"] = out["client_id"].astype(str)
    out["product"] = out["product"].astype(str)
    return out


def dreampass_cohort(df: pd.DataFrame, product_filter: str) -> pd.DataFrame:
    mask = df["product"].str.contains(product_filter, case=False, na=False)
    first_buy = (df[mask]
                 .groupby("client_id", as_index=False)["order_date"].min()
                 .rename(columns={"order_date": "first_dreampass_date"}))
    return first_buy


def month_window(month: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    start = pd.Timestamp(f"{month}-01")
    end = (start + pd.offsets.MonthEnd(0)).normalize() + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    return start, end


def april_summary(df: pd.DataFrame, cohort: pd.DataFrame, month: str,
                  product_filter: str) -> pd.DataFrame:
    start, end = month_window(month)
    period = df[(df["order_date"] >= start) & (df["order_date"] <= end)]
    cohort_period = period[period["client_id"].isin(cohort["client_id"])]
    dp_period = period[period["product"].str.contains(product_filter, case=False, na=False)]

    rows = []
    def agg(name: str, frame: pd.DataFrame) -> dict:
        return {
            "segment": name,
            "orders": len(frame),
            "unique_clients": frame["client_id"].nunique(),
            "revenue": round(frame["revenue"].sum(), 2),
            "aov": round(frame["revenue"].mean(), 2) if len(frame) else 0.0,
            "arpu": (round(frame["revenue"].sum() / frame["client_id"].nunique(), 2)
                     if frame["client_id"].nunique() else 0.0),
        }

    rows.append(agg("all_orders", period))
    rows.append(agg("dreampass_product_only", dp_period))
    rows.append(agg("dreampass_cohort_total", cohort_period))
    return pd.DataFrame(rows)


def ltv(df: pd.DataFrame, cohort: pd.DataFrame, month: str, ltv_months: int) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    _, end = month_window(month)
    start = (end.normalize() - pd.DateOffset(months=ltv_months - 1)).replace(day=1)
    window = df[(df["order_date"] >= start) & (df["order_date"] <= end)]
    window = window[window["client_id"].isin(cohort["client_id"])].copy()

    per_client = (window.groupby("client_id", as_index=False)
                  .agg(orders=("revenue", "size"),
                       revenue=("revenue", "sum"),
                       first_order=("order_date", "min"),
                       last_order=("order_date", "max")))
    per_client["ltv_13m"] = per_client["revenue"].round(2)

    if per_client.empty:
        summary = pd.DataFrame([{"clients": 0, "total_ltv": 0, "mean_ltv": 0,
                                 "median_ltv": 0, "p90_ltv": 0,
                                 "window_start": start.date(), "window_end": end.date()}])
        by_month = pd.DataFrame(columns=["month", "revenue", "orders", "clients"])
        return per_client, summary, by_month

    summary = pd.DataFrame([{
        "clients": per_client["client_id"].nunique(),
        "total_ltv": round(per_client["ltv_13m"].sum(), 2),
        "mean_ltv": round(per_client["ltv_13m"].mean(), 2),
        "median_ltv": round(per_client["ltv_13m"].median(), 2),
        "p90_ltv": round(per_client["ltv_13m"].quantile(0.9), 2),
        "window_start": start.date(),
        "window_end": end.date(),
    }])

    window["month"] = window["order_date"].dt.to_period("M").astype(str)
    by_month = (window.groupby("month", as_index=False)
                .agg(revenue=("revenue", "sum"),
                     orders=("revenue", "size"),
                     clients=("client_id", "nunique"))
                .sort_values("month"))
    by_month["revenue"] = by_month["revenue"].round(2)
    return per_client, summary, by_month


def render_report(month: str, ltv_months: int, april: pd.DataFrame,
                  cohort: pd.DataFrame, ltv_summary: pd.DataFrame,
                  by_month: pd.DataFrame) -> str:
    lines = [
        f"# DreamPass: отчёт за {month}",
        "",
        f"Когорта DreamPass (за всю историю): **{len(cohort)}** клиентов.",
        "",
        f"## Аналитика за {month}",
        april.to_markdown(index=False),
        "",
        f"## LTV за последние {ltv_months} месяцев",
        ltv_summary.to_markdown(index=False),
        "",
        "## Выручка когорты по месяцам",
        by_month.to_markdown(index=False) if not by_month.empty else "_нет данных_",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    args = parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    raw = load(args.input, args.encoding, args.sep)
    df = normalize(raw, args)

    cohort = dreampass_cohort(df, args.product_filter)
    april = april_summary(df, cohort, args.month, args.product_filter)
    per_client, ltv_sum, by_month = ltv(df, cohort, args.month, args.ltv_months)

    cohort.to_csv(args.output / "dreampass_cohort.csv", index=False)
    april.to_csv(args.output / "april_summary.csv", index=False)
    per_client.to_csv(args.output / "ltv_per_client.csv", index=False)
    ltv_sum.to_csv(args.output / "ltv_summary.csv", index=False)
    by_month.to_csv(args.output / "ltv_by_month.csv", index=False)

    report = render_report(args.month, args.ltv_months, april, cohort, ltv_sum, by_month)
    (args.output / "report.md").write_text(report, encoding="utf-8")

    print(report)
    print(f"\nФайлы сохранены в: {args.output.resolve()}")


if __name__ == "__main__":
    main()
