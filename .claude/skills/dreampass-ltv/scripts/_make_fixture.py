"""Генератор синтетической GBO-выгрузки для проверки extract_ltv.py."""
import numpy as np
import pandas as pd
from pathlib import Path

rng = np.random.default_rng(42)
N_CLIENTS = 200
START = pd.Timestamp("2025-01-01")
END = pd.Timestamp("2026-04-30")

rows = []
for cid in range(1, N_CLIENTS + 1):
    n = rng.integers(1, 12)
    days = rng.integers(0, (END - START).days, size=n)
    for d in days:
        product = rng.choice(["DreamPass", "DreamPass Plus", "Basic", "Lite", "Coffee"],
                             p=[0.20, 0.10, 0.35, 0.25, 0.10])
        rows.append({
            "customer_id": f"C{cid:05d}",
            "order_dt": (START + pd.Timedelta(days=int(d))).strftime("%Y-%m-%d"),
            "amount": round(float(rng.normal(1500, 400)), 2),
            "product_name": product,
        })

df = pd.DataFrame(rows)
out = Path(__file__).parent.parent / "fixtures" / "gbo_sample.csv"
out.parent.mkdir(exist_ok=True)
df.to_csv(out, index=False)
print(f"wrote {len(df)} rows -> {out}")
