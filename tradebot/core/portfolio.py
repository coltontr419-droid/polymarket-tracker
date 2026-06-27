"""Futures-aware paper portfolio.

Tracks a single-instrument position in contracts and computes real dollar P&L
using the contract multiplier from config.py, so results are denominated the
same way as your live TradingView account (1 ES tick = $12.50, etc).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from config import ContractSpec


@dataclass
class Trade:
    ts: datetime
    contracts: int        # signed: +buy / -sell
    price: float
    commission: float


@dataclass
class Portfolio:
    spec: ContractSpec
    cash: float
    commission_per_contract: float = 2.50

    position: int = 0          # signed contracts currently held
    avg_price: float = 0.0     # average entry price of the open position
    realized_pnl: float = 0.0
    commissions_paid: float = 0.0
    trades: list[Trade] = field(default_factory=list)
    #: round-trip P&L of each closed position, for win-rate / profit-factor.
    closed_pnls: list[float] = field(default_factory=list)

    def market_to(self, target: int, price: float, ts: datetime) -> None:
        """Adjust the position to `target` contracts, filling at `price`."""
        delta = target - self.position
        if delta == 0:
            return
        self._fill(delta, price, ts)

    def _fill(self, delta: int, price: float, ts: datetime) -> None:
        m = self.spec.multiplier
        commission = abs(delta) * self.commission_per_contract

        # Portion of the fill that reduces/closes the existing position.
        if self.position != 0 and (self.position > 0) != (delta > 0):
            closing = min(abs(delta), abs(self.position))
            direction = 1 if self.position > 0 else -1
            pnl = (price - self.avg_price) * direction * closing * m
            self.realized_pnl += pnl
            self.closed_pnls.append(pnl)
            self.cash += pnl

        new_pos = self.position + delta
        if self.position == 0 or (self.position > 0) == (delta > 0):
            # Opening or adding: blend the average price.
            total = abs(self.position) + abs(delta)
            self.avg_price = (
                (self.avg_price * abs(self.position) + price * abs(delta)) / total
            )
        elif new_pos != 0 and (new_pos > 0) != (self.position > 0):
            # Flipped through zero: the remainder opens a fresh position.
            self.avg_price = price
        elif new_pos == 0:
            self.avg_price = 0.0

        self.position = new_pos
        self.cash -= commission
        self.commissions_paid += commission
        self.trades.append(Trade(ts, delta, price, commission))

    def unrealized_pnl(self, price: float) -> float:
        if self.position == 0:
            return 0.0
        direction = 1 if self.position > 0 else -1
        return (price - self.avg_price) * direction * abs(self.position) * self.spec.multiplier

    def equity(self, price: float) -> float:
        return self.cash + self.unrealized_pnl(price)
