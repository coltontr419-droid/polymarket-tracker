"""Classic trend-following: go long when fast SMA > slow SMA, short otherwise."""
from __future__ import annotations

from tradebot.core.strategy import Strategy
from tradebot.core.types import Context


class SmaCross(Strategy):
    name = "sma_cross"
    param_space = {
        "fast": [5, 10, 15, 20, 30],
        "slow": [40, 50, 75, 100, 150],
        "size": [1, 2, 3],
    }

    def target_position(self, ctx: Context) -> int:
        fast = ctx.sma(self.fast)
        slow = ctx.sma(self.slow)
        if fast is None or slow is None:
            return 0
        if fast > slow:
            return self.size
        if fast < slow:
            return -self.size
        return 0
