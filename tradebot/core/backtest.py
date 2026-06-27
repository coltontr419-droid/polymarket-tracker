"""Event-driven backtester + performance metrics.

Design choices that keep results honest:
  * A strategy decides on bar `t` (using only data up to `t`), and the order
    fills at bar `t+1`'s OPEN. This removes look-ahead bias — you can't trade
    on a close you only knew after it printed.
  * P&L is in real dollars via the contract multiplier, so the equity curve
    and metrics match how your TradingView account would actually move.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from config import ContractSpec, COMMISSION_PER_CONTRACT, STARTING_CASH
from .portfolio import Portfolio
from .strategy import Strategy
from .types import Bar, Context


@dataclass
class BacktestResult:
    strategy: str
    equity_curve: list[float]
    final_equity: float
    net_pnl: float
    return_pct: float
    sharpe: float
    max_drawdown_pct: float
    win_rate: float
    profit_factor: float
    num_trades: int

    def score(self) -> float:
        """Single fitness number the AI loop maximizes.

        Risk-adjusted: reward Sharpe, penalize drawdown. Tweak freely — this is
        the objective your self-improving bot climbs.
        """
        return self.sharpe - 0.05 * self.max_drawdown_pct

    def summary(self) -> str:
        return (
            f"{self.strategy}\n"
            f"  net P&L      ${self.net_pnl:,.2f}  ({self.return_pct:+.2f}%)\n"
            f"  sharpe       {self.sharpe:.2f}\n"
            f"  max drawdown {self.max_drawdown_pct:.2f}%\n"
            f"  win rate     {self.win_rate:.1f}%  ({self.num_trades} trades)\n"
            f"  profit factor{self.profit_factor:.2f}\n"
            f"  score        {self.score():.3f}"
        )


def _metrics(equity: list[float], closed_pnls: list[float],
             num_trades: int, bars_per_year: float, strat_name: str) -> BacktestResult:
    eq = np.array(equity, dtype=float)
    start, end = eq[0], eq[-1]
    net = end - start
    ret_pct = (end / start - 1) * 100 if start else 0.0

    # Per-bar returns -> annualized Sharpe.
    rets = np.diff(eq) / eq[:-1]
    rets = rets[np.isfinite(rets)]
    if rets.std() > 0 and len(rets) > 1:
        sharpe = float(rets.mean() / rets.std() * np.sqrt(bars_per_year))
    else:
        sharpe = 0.0

    # Max drawdown.
    peak = np.maximum.accumulate(eq)
    dd = (eq - peak) / peak
    max_dd = float(-dd.min() * 100) if len(dd) else 0.0

    wins = [p for p in closed_pnls if p > 0]
    losses = [p for p in closed_pnls if p < 0]
    win_rate = (len(wins) / len(closed_pnls) * 100) if closed_pnls else 0.0
    gross_win, gross_loss = sum(wins), -sum(losses)
    profit_factor = (gross_win / gross_loss) if gross_loss > 0 else float("inf") if gross_win else 0.0

    return BacktestResult(
        strategy=strat_name,
        equity_curve=equity,
        final_equity=float(end),
        net_pnl=float(net),
        return_pct=float(ret_pct),
        sharpe=sharpe,
        max_drawdown_pct=max_dd,
        win_rate=float(win_rate),
        profit_factor=float(profit_factor),
        num_trades=num_trades,
    )


# Rough bars-per-year by timeframe, for Sharpe annualization.
_BARS_PER_YEAR = {
    "1m": 252 * 23 * 60, "5m": 252 * 23 * 12, "15m": 252 * 23 * 4,
    "1h": 252 * 23, "1d": 252,
}


def run_backtest(strategy: Strategy, bars: list[Bar], spec: ContractSpec,
                 timeframe: str = "1h",
                 starting_cash: float = STARTING_CASH) -> BacktestResult:
    strategy.reset()
    pf = Portfolio(spec=spec, cash=starting_cash,
                   commission_per_contract=COMMISSION_PER_CONTRACT)

    equity = [starting_cash]
    pending_target: int | None = None

    for i, bar in enumerate(bars):
        # Fill yesterday's decision at today's open (no look-ahead).
        if pending_target is not None:
            pf.market_to(pending_target, bar.open, bar.ts)
            pending_target = None

        ctx = Context(bars=bars, index=i)
        target = strategy.target_position(ctx)
        if target != pf.position:
            pending_target = target

        equity.append(pf.equity(bar.close))

    bpy = _BARS_PER_YEAR.get(timeframe, 252 * 23)
    return _metrics(equity, pf.closed_pnls, len(pf.trades), bpy, repr(strategy))
