# Futures Trading Bot — self-improving strategies on TradingView-accurate data

A research bot for **CME futures** that backtests and paper-trades strategies,
then uses an AI loop (your **Hermes** model) to perfect them — running on data
that sits at the **same price levels as your TradingView charts**.

## Why this beats the yfinance setup

TradingView isn't a data source — it's a *front-end* drawing a licensed exchange
feed. yfinance gives you delayed, adjusted, aggregated numbers from a different
source, which is why its candles never line up with where you actually trade.

This project pulls from **Databento's `GLBX.MDP3`** dataset — the real CME Globex
feed TradingView licenses — so historical and live candles match your charts
exactly. No scraping, no ToS violations, no broken websockets.

> Don't have a Databento key yet? The bundled **synthetic** data source runs the
> entire bot end-to-end with zero keys, so you can develop today and flip to real
> data later by changing one flag.

## Quick start

```bash
pip install -r requirements.txt

# 1) Backtest + AI optimization on synthetic data (no keys needed):
python run_backtest.py --strategy donchian --optimize

# 2) Live paper trading (synthetic stream):
python run_paper.py --strategy sma_cross --params '{"fast":10,"slow":50}'

# 3) The real thing — TradingView-accurate ES data via Databento:
python run_backtest.py --source databento --symbol ES --timeframe 1h \
    --start 2024-01-01 --end 2024-06-01 --strategy sma_cross --optimize
```

## How the self-improvement loop works

```
        ┌─────────────┐   propose params   ┌──────────────┐
        │  Proposer   │ ─────────────────► │  Backtester  │
        │ (Hermes or  │                    │  (real $ P&L)│
        │  random)    │ ◄───────────────── │  + metrics   │
        └─────────────┘   leaderboard      └──────────────┘
              ▲   keeps the best configs, asks for better ones
              └────────────────────────────────────────────┘
```

Each round the proposer suggests parameter sets, the backtester scores them on a
risk-adjusted objective (Sharpe minus a drawdown penalty), and the best results
feed back into the next round of proposals. Swap `--proposer random` for
`--proposer hermes` once your endpoint is configured — the loop is identical.

**Connecting Hermes:** set `HERMES_BASE_URL`, `HERMES_API_KEY`, `HERMES_MODEL`
in `.env` (Hermes behind any OpenAI-compatible server — vLLM, LM Studio, Ollama,
OpenRouter). Hermes proposes *parameters* for vetted strategy templates; it never
emits executable code, so the loop can't become an arbitrary-code-execution hole.

## Project layout

```
config.py                  Contract specs (multipliers/ticks) + env settings
run_backtest.py            Backtest + AI optimization entry point
run_paper.py               Live paper-trading entry point
tradebot/
  core/
    types.py               Bar, Side, Context (indicators a strategy sees)
    strategy.py            Strategy base class — what the AI tunes
    portfolio.py           Futures-aware paper account (real $ P&L)
    backtest.py            Event-driven engine + metrics (no look-ahead)
  data/
    base.py                DataProvider interface
    synthetic.py           Offline data — runs with no API keys
    databento_provider.py  Accurate CME futures (matches TradingView)
  strategies/
    sma_cross.py           Trend-following SMA crossover
    donchian.py            Donchian breakout (Turtle-style)
    registry.py            Templates the AI can choose among
  ai/
    optimizer.py           The propose → backtest → score → repeat loop
    hermes.py              Hermes proposer (OpenAI-compatible client)
```

## Adding your own strategy

Subclass `Strategy`, declare a `param_space` (the knobs the AI may tune), and
return a target position in contracts each bar:

```python
from tradebot.core.strategy import Strategy
from tradebot.core.types import Context

class MyStrategy(Strategy):
    name = "my_strategy"
    param_space = {"lookback": [10, 20, 50], "size": [1, 2]}

    def target_position(self, ctx: Context) -> int:
        if ctx.sma(self.lookback) and ctx.bar.close > ctx.sma(self.lookback):
            return self.size
        return 0
```

Register it in `tradebot/strategies/registry.py` and it's instantly
backtestable, optimizable, and paper-tradeable.

## Notes & roadmap

- Synthetic data is a trending random walk — expect *unrealistically* high
  Sharpe there. It only proves the plumbing; judge strategies on real Databento
  data.
- Backtests fill at the **next bar's open** to avoid look-ahead bias.
- **Live execution** (sending real orders) is intentionally not included yet.
  The natural next step is a broker adapter (e.g. Tradovate / Interactive
  Brokers, whichever you trade futures through) behind the same interface — tell
  me which broker and it bolts onto the existing `Portfolio`/strategy classes.
- TradingView **webhook alerts** can also feed signals into the live runner if
  you want TradingView itself to trigger entries (requires a paid TV plan).
