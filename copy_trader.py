"""
Copy trading paper account engine.

Monitors wallets in the copy stack for new trades and mirrors them:
  - Starting balance: $100
  - Risk per trade:   5% of current balance (scales as balance grows)
  - Position sizing:  risk_amount / entry_price = shares to buy
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx

DATA_API  = "https://data-api.polymarket.com"
GAMMA_API = "https://gamma-api.polymarket.com"

STARTING_BALANCE = 100.0
RISK_PCT         = 0.05     # 5% of balance per trade
STATE_FILE       = Path("state/copy_account.json")


# ── Account state ─────────────────────────────────────────────────────

def _empty_account() -> dict:
    return {
        "balance":      STARTING_BALANCE,
        "realized_pnl": 0.0,
        "trades":       [],
        "last_seen":    {},   # wallet → ISO ts of newest seen trade
    }


def load_account() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return _empty_account()


def save_account(acc: dict) -> None:
    STATE_FILE.write_text(json.dumps(acc, indent=2))


# ── Helpers ───────────────────────────────────────────────────────────

def _unrealized(acc: dict) -> float:
    total = 0.0
    for t in acc["trades"]:
        if t["status"] != "open":
            continue
        ep = t["entry_price"]
        cp = t["current_price"]
        shares = t["shares"]
        if t["side"] == "BUY":
            total += shares * (cp - ep)
        else:
            total += shares * (ep - cp)
    return round(total, 4)


def _open_count(acc: dict) -> int:
    return sum(1 for t in acc["trades"] if t["status"] == "open")


def _win_rate(acc: dict) -> float:
    closed = [t for t in acc["trades"] if t["status"] in ("resolved", "sold")]
    if not closed:
        return 0.0
    wins = sum(1 for t in closed if t["realized_pnl"] > 0)
    return round(wins / len(closed), 4)


# ── Monitor cycle ─────────────────────────────────────────────────────

async def _fetch_recent_activity(client: httpx.AsyncClient, address: str) -> list[dict]:
    try:
        r = await client.get(
            f"{DATA_API}/activity",
            params={"user": address, "limit": 50},
            timeout=15.0,
        )
        if r.status_code != 200:
            return []
        data = r.json()
        return data if isinstance(data, list) else data.get("data", [])
    except Exception:
        return []


async def _seed_last_seen(client: httpx.AsyncClient, address: str, acc: dict) -> None:
    """When a wallet is first added, record their latest trade so we only copy future ones."""
    if address in acc["last_seen"]:
        return
    activity = await _fetch_recent_activity(client, address)
    if activity:
        tss = [a.get("timestamp") or "" for a in activity]
        tss = [t for t in tss if t]
        acc["last_seen"][address] = max(tss) if tss else ""
    else:
        acc["last_seen"][address] = ""
    print(f"[copy] Seeded {address[:10]}… last_seen={acc['last_seen'][address][:19]}")


async def _check_wallet(
    client: httpx.AsyncClient,
    address: str,
    name: str,
    acc: dict,
) -> int:
    """Check one wallet for new trades, mirror any found. Returns count of new trades."""
    last = acc["last_seen"].get(address, "")
    activity = await _fetch_recent_activity(client, address)
    if not activity:
        return 0

    copied = 0
    newest_ts = last

    for item in activity:
        ts    = str(item.get("timestamp") or "")
        side  = str(item.get("side") or "").upper()
        price = float(item.get("price") or 0)

        if not ts or not side or side not in ("BUY", "SELL"):
            continue
        if last and ts <= last:
            continue
        if price <= 0 or price >= 1:
            continue

        trade_cost = round(acc["balance"] * RISK_PCT, 4)
        if trade_cost < 0.50:
            print("[copy] Balance too low to copy trade (< $0.50 risk)")
            continue

        shares = round(trade_cost / price, 4)
        trade = {
            "trade_id":      str(uuid.uuid4()),
            "source_wallet": address,
            "source_name":   name,
            "condition_id":  item.get("conditionId") or "",
            "question":      item.get("title") or item.get("slug") or "Unknown market",
            "slug":          item.get("slug") or "",
            "outcome":       item.get("outcome") or "Yes",
            "side":          side,
            "entry_price":   price,
            "shares":        shares,
            "cost":          trade_cost,
            "current_price": price,
            "realized_pnl":  0.0,
            "status":        "open",
            "entered_at":    datetime.now(timezone.utc).isoformat(),
            "closed_at":     None,
        }

        if side == "BUY":
            acc["balance"] -= trade_cost
            acc["balance"]  = round(acc["balance"], 4)

        acc["trades"].append(trade)
        copied += 1
        print(f"[copy] Copied {side} {item.get('title','?')[:40]} "
              f"@ {price:.3f} | size=${trade_cost:.2f} | "
              f"from {name}")

        if not newest_ts or ts > newest_ts:
            newest_ts = ts

    if newest_ts:
        acc["last_seen"][address] = newest_ts

    return copied


async def _refresh_prices(client: httpx.AsyncClient, acc: dict) -> None:
    """Fetch current market prices for open positions and check for resolution."""
    open_trades = [t for t in acc["trades"] if t["status"] == "open"]
    cids = list({t["condition_id"] for t in open_trades if t.get("condition_id")})
    if not cids:
        return

    prices: dict[str, float] = {}
    for cid in cids[:30]:
        try:
            r = await client.get(
                f"{GAMMA_API}/markets",
                params={"conditionId": cid},
                timeout=8.0,
            )
            if r.status_code != 200:
                continue
            data = r.json()
            markets = data if isinstance(data, list) else data.get("markets", [])
            for m in markets:
                ops = m.get("outcomePrices") or []
                if ops:
                    try:
                        prices[cid] = float(ops[0])
                    except Exception:
                        pass
        except Exception:
            pass

    for t in acc["trades"]:
        if t["status"] != "open":
            continue
        cid = t.get("condition_id", "")
        if cid not in prices:
            continue
        t["current_price"] = round(prices[cid], 5)

        # Check for resolution (price hits 0 or 1)
        p = prices[cid]
        if p >= 0.98 or p <= 0.02:
            won = (p >= 0.98 and t["side"] == "BUY") or \
                  (p <= 0.02 and t["side"] == "SELL")
            pnl = round(t["shares"] * (1.0 - t["entry_price"]), 4) if won \
                  else round(-t["cost"], 4)
            t["realized_pnl"] = pnl
            t["status"]       = "resolved"
            t["closed_at"]    = datetime.now(timezone.utc).isoformat()
            acc["realized_pnl"] = round(acc["realized_pnl"] + pnl, 4)
            acc["balance"]      = round(acc["balance"] + t["cost"] + pnl, 4)
            print(f"[copy] RESOLVED {t['question'][:40]} "
                  f"{'WIN' if won else 'LOSS'} pnl=${pnl:+.2f}")


# ── Public entry point ────────────────────────────────────────────────

async def run_monitor(copy_list: set[str], wallet_profiles: list[dict], acc: dict) -> None:
    """One full monitoring cycle. Call this every N seconds."""
    if not copy_list:
        return
    name_map = {w["address"]: w.get("display_name", w["address"][:10] + "…")
                for w in wallet_profiles}
    limits = httpx.Limits(max_connections=10, max_keepalive_connections=5)
    async with httpx.AsyncClient(limits=limits) as client:
        # Seed any newly-added wallets first
        for addr in list(copy_list):
            await _seed_last_seen(client, addr, acc)
        # Check for new trades
        for addr in list(copy_list):
            name = name_map.get(addr, addr[:10] + "…")
            await _check_wallet(client, addr, name, acc)
        # Refresh prices
        await _refresh_prices(client, acc)
    save_account(acc)


def account_summary(acc: dict) -> dict:
    unreal = _unrealized(acc)
    return {
        "balance":       round(acc["balance"], 2),
        "unrealized_pnl": unreal,
        "realized_pnl":  round(acc["realized_pnl"], 2),
        "total_pnl":     round(acc["realized_pnl"] + unreal, 2),
        "open_positions": _open_count(acc),
        "total_trades":  len(acc["trades"]),
        "win_rate":      _win_rate(acc),
        "trades":        list(reversed(acc["trades"])),  # newest first
    }
