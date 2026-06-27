"""Synthetic data provider — runs the whole bot with zero API keys.

Generates realistic OHLCV via a random walk with mild trending/mean-reverting
regimes, snapped to the contract's tick size. Use it to develop and smoke-test
the backtester, strategies, and AI loop, then switch to DatabentoProvider for
real, TradingView-accurate candles.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import numpy as np

from config import spec_for
from tradebot.core.types import Bar
from .base import DataProvider

_TF_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "1d": 60 * 24}


class SyntheticProvider(DataProvider):
    def __init__(self, seed: int = 42, start_price: float = 5000.0):
        self.seed = seed
        self.start_price = start_price

    def _gen(self, symbol: str, n: int, timeframe: str,
             start: datetime) -> list[Bar]:
        spec = spec_for(symbol)
        rng = np.random.default_rng(self.seed)
        step = timedelta(minutes=_TF_MINUTES.get(timeframe, 60))

        price = self.start_price
        drift = 0.0
        bars: list[Bar] = []
        ts = start
        for _ in range(n):
            # Occasionally flip into a trending regime.
            if rng.random() < 0.02:
                drift = rng.normal(0, 0.0004)
            ret = drift + rng.normal(0, 0.0025)
            new = price * (1 + ret)
            hi = max(price, new) * (1 + abs(rng.normal(0, 0.0008)))
            lo = min(price, new) * (1 - abs(rng.normal(0, 0.0008)))
            vol = float(rng.integers(500, 5000))

            t = spec.tick_size
            snap = lambda x: round(round(x / t) * t, 10)
            bars.append(Bar(ts, snap(price), snap(hi), snap(lo), snap(new), vol))
            price = new
            ts += step
        return bars

    def get_historical(self, symbol: str, start: datetime, end: datetime,
                       timeframe: str = "1h") -> list[Bar]:
        minutes = _TF_MINUTES.get(timeframe, 60)
        n = max(1, int((end - start).total_seconds() / 60 / minutes))
        return self._gen(symbol, n, timeframe, start)

    def stream_live(self, symbol: str, timeframe: str = "1m") -> Iterator[Bar]:
        """Emit an endless stream of fresh bars (for testing the live loop)."""
        ts = datetime.now(timezone.utc)
        bars = self._gen(symbol, 10_000, timeframe, ts)
        yield from bars
