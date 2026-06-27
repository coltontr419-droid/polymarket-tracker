"""Donchian breakout: go long on a new N-bar high, short on a new N-bar low.

A staple futures strategy (the original 'Turtle' system). The exit channel is
shorter than the entry channel, so winners are given room while losers are cut.
"""
from __future__ import annotations

from tradebot.core.strategy import Strategy
from tradebot.core.types import Context


class DonchianBreakout(Strategy):
    name = "donchian"
    param_space = {
        "entry": [20, 40, 55, 80],
        "exit": [10, 20, 30],
        "size": [1, 2, 3],
    }

    def target_position(self, ctx: Context) -> int:
        # Use channels formed by *prior* bars (exclude the current close).
        if ctx.index < self.entry + 1:
            return 0
        prior = Context(bars=ctx.bars, index=ctx.index - 1)
        hi_entry = prior.highest(self.entry)
        lo_entry = prior.lowest(self.entry)
        hi_exit = prior.highest(self.exit)
        lo_exit = prior.lowest(self.exit)
        price = ctx.bar.close

        held = getattr(self, "_pos", 0)
        if held <= 0 and price >= hi_entry:
            held = self.size
        elif held >= 0 and price <= lo_entry:
            held = -self.size
        elif held > 0 and lo_exit is not None and price <= lo_exit:
            held = 0
        elif held < 0 and hi_exit is not None and price >= hi_exit:
            held = 0
        self._pos = held
        return held

    def reset(self) -> None:
        self._pos = 0
