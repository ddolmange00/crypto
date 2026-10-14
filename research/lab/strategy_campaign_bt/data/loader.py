"""Synthetic + CSV loader. Time order preserved; splits are contiguous."""
from __future__ import annotations

import csv
import random

from .models import Bar


def generate_bars(n: int, seed: int, start_price: float = 100.0) -> list[Bar]:
    rng = random.Random(seed)
    bars: list[Bar] = []
    price = start_price
    # regime blocks to create ADVANCE/PULLBACK/RESUME structure deterministically
    for i in range(n):
        drift = 0.0012 if (i // 250) % 2 == 0 else -0.0006
        shock = 0.0
        if i in (600, 1300):
            shock = -0.03  # SHOCK bars
        ret = drift + rng.gauss(0, 0.008) + shock
        o = price
        c = o * (1 + ret)
        h = max(o, c) * (1 + abs(rng.gauss(0, 0.002)))
        low = min(o, c) * (1 - abs(rng.gauss(0, 0.002)))
        bars.append(Bar(idx=i, ts=i, open=o, high=h, low=low, close=c,
                        volume=1000.0 + rng.random() * 500.0))
        price = c
    return bars


def load_csv(path: str) -> list[Bar]:
    bars: list[Bar] = []
    with open(path, newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            bars.append(Bar(idx=i, ts=int(row.get("ts", i)),
                            open=float(row["open"]), high=float(row["high"]),
                            low=float(row["low"]), close=float(row["close"]),
                            volume=float(row.get("volume", 0.0))))
    return bars


def time_splits(bars: list[Bar], train: float, val: float,
                test: float, holdout: float) -> dict[str, list[Bar]]:
    n = len(bars)
    i1 = int(n * train)
    i2 = i1 + int(n * val)
    i3 = i2 + int(n * test)
    return {"TRAIN": bars[:i1], "VAL": bars[i1:i2],
            "TEST": bars[i2:i3], "HOLDOUT": bars[i3:]}
