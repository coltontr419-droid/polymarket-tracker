#!/usr/bin/env python3
"""Live paper trading: stream bars, drive a strategy, track P&L in real time.

The strategy and portfolio are the exact same classes the backtester uses, so a
config you optimized offline behaves identically here — only the data source is
live instead of historical.

Examples:
    # Dry run on the synthetic stream (no keys):
    python run_paper.py --strategy donchian --fast-demo

    # Live ES via Databento:
    python run_paper.py --source databento --symbol ES --timeframe 1m \
        --strategy sma_cross --fast 10 --slow 50
"""
from __future__ import annotations

import argparse
import json

from config import spec_for, STARTING_CASH, COMMISSION_PER_CONTRACT
from tradebot.core.portfolio import Portfolio
from tradebot.core.types import Context
from tradebot.strategies.registry import get as get_strategy


def make_provider(source: str):
    if source == "synthetic":
        from tradebot.data.synthetic import SyntheticProvider
        return SyntheticProvider()
    if source == "databento":
        from tradebot.data.databento_provider import DatabentoProvider
        return DatabentoProvider()
    raise ValueError(f"Unknown source: {source}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--source", default="synthetic", choices=["synthetic", "databento"])
    p.add_argument("--symbol", default="ES")
    p.add_argument("--timeframe", default="1m")
    p.add_argument("--strategy", default="sma_cross")
    p.add_argument("--params", default="{}", help='JSON, e.g. \'{"fast":10,"slow":50}\'')
    p.add_argument("--max-bars", type=int, default=200, help="stop after N bars (0 = run forever)")
    args = p.parse_args()

    spec = spec_for(args.symbol)
    strategy = get_strategy(args.strategy)(**json.loads(args.params))
    strategy.reset()
    pf = Portfolio(spec=spec, cash=STARTING_CASH,
                   commission_per_contract=COMMISSION_PER_CONTRACT)
    provider = make_provider(args.source)

    print(f"Paper trading {args.symbol} {args.timeframe} | {strategy} | "
          f"start ${STARTING_CASH:,.0f}\n")

    history = []
    for n, bar in enumerate(provider.stream_live(args.symbol, args.timeframe)):
        # Fill the prior decision at this bar's open (matches backtest logic).
        history.append(bar)
        ctx = Context(bars=history, index=len(history) - 1)
        target = strategy.target_position(ctx)
        if target != pf.position:
            pf.market_to(target, bar.open, bar.ts)

        eq = pf.equity(bar.close)
        print(f"[{bar.ts:%Y-%m-%d %H:%M}] {bar.close:>10.2f} | "
              f"pos {pf.position:+d} | equity ${eq:,.2f} | "
              f"realized ${pf.realized_pnl:,.2f}")

        if args.max_bars and n + 1 >= args.max_bars:
            break

    print(f"\nFinal equity ${pf.equity(history[-1].close):,.2f} | "
          f"{len(pf.trades)} fills | commissions ${pf.commissions_paid:,.2f}")


if __name__ == "__main__":
    main()
