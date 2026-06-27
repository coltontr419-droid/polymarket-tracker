"""The self-improvement loop: propose -> backtest -> score -> keep best -> repeat.

Two proposers ship in the box:
  * RandomSearchProposer — samples the param space, works with no AI at all.
  * HermesProposer       — asks your Hermes model for smarter suggestions.

Both implement the same `propose()` signature, so you can start with random
search and drop Hermes in once your endpoint is live. The loop is identical;
only the source of proposals changes.
"""
from __future__ import annotations

import itertools
import random
from dataclasses import dataclass

from config import ContractSpec
from tradebot.core.backtest import run_backtest, BacktestResult
from tradebot.core.strategy import Strategy
from tradebot.core.types import Bar


class RandomSearchProposer:
    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def propose(self, strategy_name: str, param_space: dict,
                leaderboard: list[dict], n: int) -> list[dict]:
        return [
            {k: self.rng.choice(v) for k, v in param_space.items()}
            for _ in range(n)
        ]


@dataclass
class Candidate:
    params: dict
    result: BacktestResult

    @property
    def score(self) -> float:
        return self.result.score()


def _grid(param_space: dict) -> list[dict]:
    keys = list(param_space)
    return [dict(zip(keys, combo)) for combo in itertools.product(*param_space.values())]


def optimize(strategy_cls: type[Strategy], bars: list[Bar], spec: ContractSpec,
             *, timeframe: str = "1h", rounds: int = 5, per_round: int = 8,
             proposer=None, exhaustive_first: bool = False) -> list[Candidate]:
    """Run the improvement loop and return candidates ranked best-first.

    Set `exhaustive_first=True` to grid-search the whole space once up front
    (good when it's small), otherwise every round comes from the proposer.
    """
    proposer = proposer or RandomSearchProposer()
    space = strategy_cls.param_space
    seen: set[tuple] = set()
    results: list[Candidate] = []

    def evaluate(param_sets: list[dict]) -> None:
        for params in param_sets:
            key = tuple(sorted(params.items()))
            if key in seen or len(params) != len(space):
                continue
            seen.add(key)
            res = run_backtest(strategy_cls(**params), bars, spec, timeframe)
            results.append(Candidate(params, res))

    if exhaustive_first:
        evaluate(_grid(space))
    results.sort(key=lambda c: c.score, reverse=True)

    for r in range(rounds):
        leaderboard = [{"params": c.params, "score": round(c.score, 3)}
                       for c in results[:10]]
        proposals = proposer.propose(strategy_cls.name, space, leaderboard, per_round)
        if not proposals:  # proposer gave nothing usable; fall back to random
            proposals = RandomSearchProposer(seed=r).propose(
                strategy_cls.name, space, leaderboard, per_round)
        evaluate(proposals)
        results.sort(key=lambda c: c.score, reverse=True)

    return results
