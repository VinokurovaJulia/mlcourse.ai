"""Синтетика для проверки sales_trend.py — три бренда, 18 месяцев, шок в марте 2025."""
import numpy as np
import pandas as pd
from pathlib import Path

rng = np.random.default_rng(7)
brands = ["Oojo", "DreamPass", "SmartFares"]
months = pd.period_range("2024-11", "2026-04", freq="M")
rows = []
for b in brands:
    base = {"Oojo": 1_200_000, "DreamPass": 800_000, "SmartFares": 600_000}[b]
    for i, m in enumerate(months):
        seasonal = 1 + 0.15 * np.sin(i / 12 * 2 * np.pi)
        trend = 1 + 0.005 * i
        shock = 0.55 if (b == "Oojo" and str(m) == "2025-03") else 1.0  # обвал
        noise = rng.normal(1.0, 0.05)
        revenue = base * seasonal * trend * shock * noise
        n_orders = int(revenue / 1500)
        for _ in range(n_orders):
            dt = m.to_timestamp() + pd.Timedelta(days=int(rng.integers(0, 28)))
            rows.append({
                "order_dt": dt.strftime("%Y-%m-%d"),
                "amount": round(float(rng.normal(1500, 300)), 2),
                "brand": b,
                "customer_id": f"C{rng.integers(1, 5000):05d}",
            })
df = pd.DataFrame(rows)
out = Path(__file__).parent.parent / "fixtures" / "sales_sample.csv"
out.parent.mkdir(exist_ok=True)
df.to_csv(out, index=False)
print(f"wrote {len(df)} rows → {out}")
