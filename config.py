"""Project-wide configuration: futures contract specs and env settings.

Contract specs let the paper portfolio compute real dollar P&L. Multipliers
and tick sizes are the official CME values, so a 1-tick move on ES is
$12.50 (0.25 x $50), exactly like your TradingView account.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:  # dotenv is optional
    pass


@dataclass(frozen=True)
class ContractSpec:
    symbol: str          # root symbol, e.g. "ES"
    name: str
    multiplier: float    # dollars of P&L per 1.0 of price move, per contract
    tick_size: float     # minimum price increment
    exchange: str = "GLBX.MDP3"   # Databento dataset for CME Globex

    @property
    def tick_value(self) -> float:
        return self.multiplier * self.tick_size


# Common CME futures. Add more as needed — values are the official specs.
CONTRACT_SPECS: dict[str, ContractSpec] = {
    "ES":  ContractSpec("ES",  "E-mini S&P 500",      50.0,  0.25),
    "MES": ContractSpec("MES", "Micro E-mini S&P 500", 5.0,  0.25),
    "NQ":  ContractSpec("NQ",  "E-mini Nasdaq-100",   20.0,  0.25),
    "MNQ": ContractSpec("MNQ", "Micro E-mini Nasdaq",  2.0,  0.25),
    "YM":  ContractSpec("YM",  "E-mini Dow",           5.0,  1.0),
    "RTY": ContractSpec("RTY", "E-mini Russell 2000", 50.0,  0.10),
    "CL":  ContractSpec("CL",  "Crude Oil",         1000.0,  0.01),
    "GC":  ContractSpec("GC",  "Gold",               100.0,  0.10),
    "MGC": ContractSpec("MGC", "Micro Gold",          10.0,  0.10),
    "6E":  ContractSpec("6E",  "Euro FX",          125000.0, 0.00005),
}


def spec_for(symbol: str) -> ContractSpec:
    """Look up a contract spec by root symbol (e.g. 'ES' from 'ES.c.0')."""
    root = symbol.split(".")[0].upper()
    if root not in CONTRACT_SPECS:
        raise KeyError(
            f"No contract spec for {root!r}. Add it to CONTRACT_SPECS in config.py."
        )
    return CONTRACT_SPECS[root]


# ── Env-backed settings ────────────────────────────────────────────────
DATABENTO_API_KEY = os.getenv("DATABENTO_API_KEY", "")
HERMES_BASE_URL   = os.getenv("HERMES_BASE_URL", "")
HERMES_API_KEY    = os.getenv("HERMES_API_KEY", "not-needed")
HERMES_MODEL      = os.getenv("HERMES_MODEL", "")

# Paper trading defaults
STARTING_CASH    = float(os.getenv("STARTING_CASH", "100000"))
COMMISSION_PER_CONTRACT = float(os.getenv("COMMISSION_PER_CONTRACT", "2.50"))
