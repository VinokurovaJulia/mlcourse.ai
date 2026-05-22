#!/usr/bin/env python3
"""Анализ изменения объёмов продаж по выгрузке транзакций.

Считает помесячные агрегаты, MoM/YoY-дельты, сравнение двух фокусных
месяцев и детектор аномалий по z-score. Опционально разбивает все
таблицы по сегменту (бренд / страна / канал / SKU).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Sales trend / period-comparison analyzer")
    p.add_argument("--input", required=True, type=Path, help="CSV или XLSX")
    p.add_argument("--output", type=Path, default=Path("./out"))
    p.add_argument("--date-col", default="order_date")
    p.add_argument("--revenue-col", default="revenue")
    p.add_argument("--client-col", default=None,
                   help="Колонка client_id для unique_clients/ARPU (опционально)")
    p.add_argument("--group-by", default=None,
                   help="Колонка для сегментации: brand/country/channel/product")
    p.add_argument("--baseline", default=None, help="Базовый месяц YYYY-MM")
    p.add_argument("--current", default=None, help="Текущий месяц YYYY-MM")
    p.add_argument("--trailing-months", type=int, default=13,
                   help="Окно MoM-тренда от --current назад")
    p.add_argument("--z-threshold", type=float, default=2.0,
                   help="Порог |z-score| для аномалий MoM-прироста")
    p.add_argument("--encoding", default="utf-8")
    p.add_argument("--sep", default=",")
    return p.parse_args()


def load(path: Path, encoding: str, sep: str) -> pd.DataFrame:
    if not path.exists():
        sys.exit(f"Файл не найден: {path}")
    if path.suffix.lower() in {".xlsx", ".xls"}:
        return pd.read_excel(path)
    return pd.read_csv(path, encoding=encoding, sep=sep)


def normalize(df: pd.DataFrame, args: argparse.Namespace) -> pd.DataFrame:
    required = {args.date_col, args.revenue_col}
    if args.group_by:
        required.add(args.group_by)
    if args.client_col:
        required.add(args.client_col)
    missing = required - set(df.columns)
    if missing:
        sys.exit(f"Нет колонок: {sorted(missing)}. Найдены: {list(df.columns)}")

    rename = {args.date_col: "date", args.revenue_col: "revenue"}
    if args.group_by:
        rename[args.group_by] = "group"
    if args.client_col:
        rename[args.client_col] = "client_id"

    out = df.rename(columns=rename).copy()
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    out["revenue"] = pd.to_numeric(out["revenue"], errors="coerce")
    out = out.dropna(subset=["date", "revenue"])
    out["month"] = out["date"].dt.to_period("M").astype(str)
    if "group" not in out.columns:
        out["group"] = "all"
    return out


def monthly_aggregate(df: pd.DataFrame, has_client: bool) -> pd.DataFrame:
    agg = {"revenue": "sum", "date": "size"}
    if has_client:
        agg["client_id"] = "nunique"
    g = df.groupby(["month", "group"], as_index=False).agg(agg)
    g = g.rename(columns={"date": "orders", "client_id": "unique_clients"})
    g["aov"] = (g["revenue"] / g["orders"]).round(2)
    if has_client:
        g["arpu"] = (g["revenue"] / g["unique_clients"]).round(2)
    g["revenue"] = g["revenue"].round(2)
    return g.sort_values(["group", "month"]).reset_index(drop=True)


def period_compare(monthly: pd.DataFrame, baseline: str | None,
                   current: str | None) -> pd.DataFrame:
    if not baseline or not current:
        return pd.DataFrame()
    b = monthly[monthly["month"] == baseline].set_index("group")
    c = monthly[monthly["month"] == current].set_index("group")
    if b.empty and c.empty:
        return pd.DataFrame()
    groups = sorted(set(b.index) | set(c.index))
    rows = []
    for g in groups:
        b_rev = float(b.loc[g, "revenue"]) if g in b.index else 0.0
        c_rev = float(c.loc[g, "revenue"]) if g in c.index else 0.0
        delta = c_rev - b_rev
        pct = (delta / b_rev * 100) if b_rev else np.nan
        rows.append({
            "group": g,
            f"revenue_{baseline}": round(b_rev, 2),
            f"revenue_{current}": round(c_rev, 2),
            "delta": round(delta, 2),
            "delta_pct": round(pct, 1) if pd.notna(pct) else None,
        })
    return (pd.DataFrame(rows)
            .sort_values("delta", ascending=False)
            .reset_index(drop=True))


def mom_trend(monthly: pd.DataFrame, current: str | None, trailing: int) -> pd.DataFrame:
    end = pd.Period(current, freq="M") if current else pd.Period(monthly["month"].max(), freq="M")
    start = end - (trailing - 1)
    months = pd.period_range(start, end, freq="M").astype(str)
    df = monthly[monthly["month"].isin(months)].copy()
    df = df.sort_values(["group", "month"])
    df["revenue_prev"] = df.groupby("group")["revenue"].shift(1)
    df["mom_delta"] = (df["revenue"] - df["revenue_prev"]).round(2)
    df["mom_pct"] = ((df["mom_delta"] / df["revenue_prev"]) * 100).round(1)
    return df.reset_index(drop=True)


def yoy_compare(monthly: pd.DataFrame) -> pd.DataFrame:
    df = monthly.copy().sort_values(["group", "month"])
    df["month_period"] = pd.PeriodIndex(df["month"], freq="M")
    df["prev_month_period"] = df["month_period"] - 12
    prev = df[["group", "month_period", "revenue"]].rename(
        columns={"month_period": "prev_month_period", "revenue": "revenue_yoy_prev"})
    merged = df.merge(prev, on=["group", "prev_month_period"], how="left")
    merged["yoy_delta"] = (merged["revenue"] - merged["revenue_yoy_prev"]).round(2)
    merged["yoy_pct"] = ((merged["yoy_delta"] / merged["revenue_yoy_prev"]) * 100).round(1)
    cols = ["month", "group", "revenue", "revenue_yoy_prev", "yoy_delta", "yoy_pct"]
    return merged[cols].dropna(subset=["revenue_yoy_prev"]).reset_index(drop=True)


def find_anomalies(mom: pd.DataFrame, z_threshold: float) -> pd.DataFrame:
    rows = []
    for group, sub in mom.groupby("group"):
        pct = sub["mom_pct"].dropna()
        if len(pct) < 3:
            continue
        mu = pct.mean()
        sigma = pct.std(ddof=0)
        if sigma == 0 or pd.isna(sigma):
            continue
        sub = sub.assign(z=(sub["mom_pct"] - mu) / sigma)
        flagged = sub[sub["z"].abs() >= z_threshold]
        for _, r in flagged.iterrows():
            rows.append({
                "group": group,
                "month": r["month"],
                "revenue": r["revenue"],
                "mom_pct": r["mom_pct"],
                "z": round(float(r["z"]), 2),
                "direction": "drop" if r["mom_pct"] < 0 else "spike",
            })
    return pd.DataFrame(rows).sort_values("z", key=lambda c: c.abs(), ascending=False).reset_index(drop=True)


def render_report(args: argparse.Namespace, monthly: pd.DataFrame,
                  compare: pd.DataFrame, mom: pd.DataFrame,
                  yoy: pd.DataFrame, anomalies: pd.DataFrame) -> str:
    lines = ["# Sales Trend Report", ""]
    if args.baseline and args.current:
        lines += [
            f"## Сравнение {args.baseline} vs {args.current}",
            compare.to_markdown(index=False) if not compare.empty else "_нет данных_",
            "",
        ]
        if not compare.empty:
            top_up = compare.head(3)
            top_down = compare.tail(3).iloc[::-1]
            lines += ["**Топ роста:**",
                      top_up[["group", "delta", "delta_pct"]].to_markdown(index=False),
                      "", "**Топ падения:**",
                      top_down[["group", "delta", "delta_pct"]].to_markdown(index=False), ""]

    lines += [f"## MoM-тренд (trailing {args.trailing_months} мес)",
              mom.tail(args.trailing_months * mom["group"].nunique())
                 .to_markdown(index=False),
              ""]

    if not yoy.empty:
        lines += ["## YoY (последние 6 месяцев)",
                  yoy.tail(6 * yoy["group"].nunique()).to_markdown(index=False), ""]

    lines += [f"## Аномалии (|z| ≥ {args.z_threshold})",
              anomalies.to_markdown(index=False) if not anomalies.empty
              else "_не обнаружены_", ""]
    return "\n".join(lines)


def main() -> None:
    args = parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    raw = load(args.input, args.encoding, args.sep)
    df = normalize(raw, args)

    has_client = args.client_col is not None
    monthly = monthly_aggregate(df, has_client)
    compare = period_compare(monthly, args.baseline, args.current)
    mom = mom_trend(monthly, args.current, args.trailing_months)
    yoy = yoy_compare(monthly)
    anomalies = find_anomalies(mom, args.z_threshold)

    monthly.to_csv(args.output / "monthly_revenue.csv", index=False)
    if not compare.empty:
        compare.to_csv(args.output / "period_compare.csv", index=False)
    mom.to_csv(args.output / "mom_trend.csv", index=False)
    yoy.to_csv(args.output / "yoy_compare.csv", index=False)
    anomalies.to_csv(args.output / "anomalies.csv", index=False)

    report = render_report(args, monthly, compare, mom, yoy, anomalies)
    (args.output / "report.md").write_text(report, encoding="utf-8")
    print(report)
    print(f"\nФайлы: {args.output.resolve()}")


if __name__ == "__main__":
    main()
