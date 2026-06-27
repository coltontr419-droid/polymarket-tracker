"""Registry of available strategy templates the AI can choose among."""
from __future__ import annotations

from tradebot.core.strategy import Strategy
from .sma_cross import SmaCross
from .donchian import DonchianBreakout

REGISTRY: dict[str, type[Strategy]] = {
    SmaCross.name: SmaCross,
    DonchianBreakout.name: DonchianBreakout,
}


def get(name: str) -> type[Strategy]:
    if name not in REGISTRY:
        raise KeyError(f"Unknown strategy {name!r}. Available: {list(REGISTRY)}")
    return REGISTRY[name]
