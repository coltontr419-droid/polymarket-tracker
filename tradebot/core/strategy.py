"""The strategy interface — the thing the Hermes AI reads, scores, and tunes.

A strategy is a small, parameterized object. On each bar it returns a *target
position* in signed contracts (e.g. +2 = long 2, -1 = short 1, 0 = flat). The
backtester and the live paper runner both drive strategies through this exact
same interface, so anything you backtest can go live unchanged.

`param_space` is what makes the AI loop work: it declares the tunable knobs and
their allowed values, so the optimizer (random search today, Hermes tomorrow)
can propose new configurations and have them scored automatically.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from .types import Context


class Strategy(ABC):
    #: Human-readable name, shown in leaderboards.
    name: str = "unnamed"

    #: Declares tunable parameters: {param_name: [allowed values...]}.
    #: The AI optimizer samples from this to propose new variants.
    param_space: dict[str, list] = {}

    def __init__(self, **params):
        # Start from the midpoint of each declared range, then apply overrides.
        defaults = {k: v[len(v) // 2] for k, v in self.param_space.items()}
        defaults.update(params)
        self.params = defaults
        for k, v in defaults.items():
            setattr(self, k, v)

    @abstractmethod
    def target_position(self, ctx: Context) -> int:
        """Return desired net position in contracts for the current bar."""
        ...

    def reset(self) -> None:
        """Clear any internal state between backtest runs. Override if needed."""

    def __repr__(self) -> str:
        kv = ", ".join(f"{k}={v}" for k, v in self.params.items())
        return f"{self.name}({kv})"
