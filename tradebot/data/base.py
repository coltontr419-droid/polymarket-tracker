"""Data provider interface — swap the source without touching strategy code."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from datetime import datetime

from tradebot.core.types import Bar


class DataProvider(ABC):
    @abstractmethod
    def get_historical(self, symbol: str, start: datetime, end: datetime,
                       timeframe: str = "1h") -> list[Bar]:
        """Return historical bars for backtesting."""
        ...

    def stream_live(self, symbol: str, timeframe: str = "1m") -> Iterator[Bar]:
        """Yield bars as they close, for live paper trading.

        Optional — only providers that support real-time feeds implement it.
        """
        raise NotImplementedError(
            f"{type(self).__name__} does not support live streaming."
        )
