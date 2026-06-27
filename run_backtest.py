#!/usr/bin/env python3
"""Backtest + AI self-improvement loop.

Examples:
    # Smoke-test with synthetic data, no API keys needed:
    python run_backtest.py --strategy donchian --optimize

    # Real, TradingView-accurate ES data via Databento:
    python run_backtest.py --source databento --symbol ES --timeframe 1h \
        --start 2024-01-01 --end 2024-06-01 --strategy sma_cross --optimize

    # Let Hermes drive the proposals (needs HERMES_* in .env):
    python run_backtest.py --strategy sma_cross --optimize --proposer hermes
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from config import spec_for
from tradebot.core.backtest import run_backtest
from tradebot.strategies.registry import get as get_strategy
from tradebot.ai.optimizer import optimize, RandomSearchProposer


def make_provider(source: str):
    if source == "synthetic":
        from tradebot.data.synthetic import SyntheticProvider
        return SyntheticProvider()
    if source == "databento":
        from tradebot.data.databento_provider import DatabentoProvider
        return DatabentoProvider()
    raise ValueError(f"Unknown source: {source}")


def make_proposer(name: str):
    if name == "random":
        return RandomSearchProposer()
    if name == "hermes":
        from tradebot.ai.hermes import HermesProposer
        return HermesProposer()
    raise ValueError(f"Unknown proposer: {name}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--source", default="synthetic", choices=["synthetic", "databento"])
    p.add_argument("--symbol", default="ES")
    p.add_argument("--timeframe", default="1h")
    p.add_argument("--start", default=None, help="YYYY-MM-DD")
    p.add_argument("--end", default=None, help="YYYY-MM-DD")
    p.add_argument("--strategy", default="sma_cross")
    p.add_argument("--optimize", action="store_true", help="run the AI improvement loop")
    p.add_argument("--proposer", default="random", choices=["random", "hermes"])
    p.add_argument("--rounds", type=int, default=5)
    args = p.parse_args()

    end = datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc) if args.end \
        else datetime.now(timezone.utc)
    start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc) if args.start \
        else end - timedelta(days=180)

    spec = spec_for(args.symbol)
    provider = make_provider(args.source)
    print(f"Loading {args.symbol} {args.timeframe} from {args.source} "
          f"({start.date()} → {end.date()})…")
    bars = provider.get_historical(args.symbol, start, end, args.timeframe)
    print(f"  {len(bars)} bars\n")

    strategy_cls = get_strategy(args.strategy)

    if args.optimize:
        print(f"Optimizing {args.strategy} with '{args.proposer}' proposer "
              f"over {args.rounds} rounds…\n")
        candidates = optimize(
            strategy_cls, bars, spec, timeframe=args.timeframe,
            rounds=args.rounds, proposer=make_proposer(args.proposer),
            exhaustive_first=True,
        )
        print("─" * 56)
        print(f"Top 5 of {len(candidates)} configurations:\n")
        for c in candidates[:5]:
            print(c.result.summary(), "\n")
        print("Best params:", candidates[0].params)
    else:
        result = run_backtest(strategy_cls(), bars, spec, args.timeframe)
        print(result.summary())


if __name__ == "__main__":
    main()
