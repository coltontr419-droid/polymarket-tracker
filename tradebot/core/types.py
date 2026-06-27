"""Shared value types: bars, signals, and the strategy context."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum

import numpy as np


@dataclass(frozen=True)
class Bar:
    """A single OHLCV candle. `ts` is timezone-aware UTC."""
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


class Side(IntEnum):
    FLAT = 0
    LONG = 1
    SHORT = -1


@dataclass
class Context:
    """What a strategy sees on each bar.

    Holds the full history of bars up to and including the current one, plus
    cached numpy arrays so indicator math is cheap. A strategy must never look
    past `index` — the backtester only ever fills the arrays up to the current
    bar, so look-ahead bias is structurally impossible.
    """
    bars: list[Bar]
    index: int  # index of the current (most recent) bar

    @property
    def bar(self) -> Bar:
        return self.bars[self.index]

    @property
    def closes(self) -> np.ndarray:
        return np.array([b.close for b in self.bars[: self.index + 1]], dtype=float)

    @property
    def highs(self) -> np.ndarray:
        return np.array([b.high for b in self.bars[: self.index + 1]], dtype=float)

    @property
    def lows(self) -> np.ndarray:
        return np.array([b.low for b in self.bars[: self.index + 1]], dtype=float)

    def sma(self, period: int) -> float | None:
        c = self.closes
        if len(c) < period:
            return None
        return float(c[-period:].mean())

    def highest(self, period: int) -> float | None:
        h = self.highs
        if len(h) < period:
            return None
        return float(h[-period:].max())

    def lowest(self, period: int) -> float | None:
        low = self.lows
        if len(low) < period:
            return None
        return float(low[-period:].min())

    def atr(self, period: int) -> float | None:
        """Average true range — useful for volatility-scaled stops/sizing."""
        if self.index < period:
            return None
        trs = []
        for i in range(self.index - period + 1, self.index + 1):
            cur, prev = self.bars[i], self.bars[i - 1]
            tr = max(
                cur.high - cur.low,
                abs(cur.high - prev.close),
                abs(cur.low - prev.close),
            )
            trs.append(tr)
        return float(np.mean(trs))
