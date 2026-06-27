"""Databento provider — accurate CME futures that match TradingView exactly.

Why this fixes the yfinance problem: GLBX.MDP3 is the real CME Globex MDP 3.0
feed, the same source TradingView licenses for CME futures. Pull from it and
your candles sit at the identical price levels you trade on — no scraping, no
delayed/aggregated data.

Symbols use Databento's continuous-contract syntax, e.g. "ES.c.0" = the front
month rolled on the calendar. Set DATABENTO_API_KEY in your .env.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

from config import DATABENTO_API_KEY
from tradebot.core.types import Bar
from .base import DataProvider

# Map our timeframe labels to Databento OHLCV schemas.
_SCHEMA = {"1s": "ohlcv-1s", "1m": "ohlcv-1m", "1h": "ohlcv-1h", "1d": "ohlcv-1d"}


def _to_continuous(symbol: str) -> str:
    """Accept 'ES' or 'ES.c.0'; default bare roots to the front month."""
    return symbol if "." in symbol else f"{symbol}.c.0"


class DatabentoProvider(DataProvider):
    def __init__(self, api_key: str | None = None, dataset: str = "GLBX.MDP3"):
        self.api_key = api_key or DATABENTO_API_KEY
        self.dataset = dataset
        if not self.api_key:
            raise RuntimeError(
                "DATABENTO_API_KEY is not set. Add it to .env, or use "
                "SyntheticProvider to develop without a key."
            )
        try:
            import databento as db
        except ImportError as e:
            raise RuntimeError("Run: pip install databento") from e
        self._db = db
        self._hist = db.Historical(self.api_key)

    def get_historical(self, symbol: str, start: datetime, end: datetime,
                       timeframe: str = "1h") -> list[Bar]:
        schema = _SCHEMA.get(timeframe)
        if schema is None:
            raise ValueError(f"Unsupported timeframe for Databento: {timeframe}")

        data = self._hist.timeseries.get_range(
            dataset=self.dataset,
            schema=schema,
            symbols=_to_continuous(symbol),
            stype_in="continuous",
            start=start,
            end=end,
        )
        df = data.to_df()  # prices already scaled to floats; index = ts_event
        bars: list[Bar] = []
        for ts, row in df.iterrows():
            bars.append(Bar(
                ts=ts.to_pydatetime(),
                open=float(row["open"]), high=float(row["high"]),
                low=float(row["low"]), close=float(row["close"]),
                volume=float(row["volume"]),
            ))
        return bars

    def stream_live(self, symbol: str, timeframe: str = "1m") -> Iterator[Bar]:
        schema = _SCHEMA.get(timeframe, "ohlcv-1m")
        live = self._db.Live(self.api_key)
        live.subscribe(
            dataset=self.dataset,
            schema=schema,
            symbols=_to_continuous(symbol),
            stype_in="continuous",
        )
        for record in live:
            # OHLCVMsg carries fixed-point prices scaled by 1e-9.
            if hasattr(record, "open") and hasattr(record, "close"):
                s = 1e-9
                yield Bar(
                    ts=datetime.fromtimestamp(record.ts_event / 1e9),
                    open=record.open * s, high=record.high * s,
                    low=record.low * s, close=record.close * s,
                    volume=float(getattr(record, "volume", 0)),
                )
