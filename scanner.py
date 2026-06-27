"""
Polymarket wallet scanner and consistency analyzer.

Pulls the public leaderboard (up to 500 wallets), fetches each wallet's
trade history, and scores them for consistency — filtering out one-time
gamblers who got lucky on a single big bet.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import math
import os
import time as _time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
from dotenv import load_dotenv

# Load .env from tracker dir, then fall back to sibling polymarket-ai project
load_dotenv(Path(__file__).parent / ".env")
if not os.getenv("POLY_API_KEY"):
    load_dotenv(Path(__file__).parent.parent / "polymarket-ai" / ".env")

DATA_API  = "https://data-api.polymarket.com"
GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API  = "https://clob.polymarket.com"

# Support both naming conventions
_API_KEY        = os.getenv("POLY_API_KEY") or os.getenv("QCX_API_KEY", "")
_API_SECRET     = os.getenv("POLY_API_SECRET") or os.getenv("QCX_PRIVATE_KEY", "")
_API_PASSPHRASE = os.getenv("POLY_API_PASSPHRASE", "")  # optional

if _API_KEY:
    print(f"[scanner] API credentials loaded (key …{_API_KEY[-6:]})")
else:
    print("[scanner] No POLY_API_KEY found — will use public endpoints only")


def _clob_headers(method: str = "GET", path: str = "/", body: str = "") -> dict:
    """L1 HMAC-SHA256 auth headers for the Polymarket CLOB API."""
    if not _API_KEY:
        return {}
    ts  = str(int(_time.time()))
    msg = ts + method.upper() + path + body
    try:
        padded = _API_SECRET.replace("-", "+").replace("_", "/")
        padded += "=" * ((4 - len(padded) % 4) % 4)
        secret = base64.b64decode(padded)
        sig = base64.b64encode(
            hmac.new(secret, msg.encode(), hashlib.sha256).digest()
        ).decode()
    except Exception:
        return {}
    headers = {
        "POLY-API-KEY":       _API_KEY,
        "POLY-API-SIGNATURE": sig,
        "POLY-API-TIMESTAMP": ts,
        "Content-Type":       "application/json",
    }
    if _API_PASSPHRASE:
        headers["POLY-API-PASSPHRASE"] = _API_PASSPHRASE
    return headers

# ── Filters ───────────────────────────────────────────────────────────
MIN_UNIQUE_MARKETS  = 10    # must have traded at least 10 distinct markets
MIN_WIN_RATE        = 0.45  # at least 45% of closed positions were profitable
MIN_PROFIT_FACTOR   = 1.1   # gross profit / gross loss > 1.1
SCAN_LIMIT          = 500   # wallets to pull from leaderboard
TOP_N               = 50    # wallets returned to dashboard
CONCURRENCY         = 20    # concurrent activity fetches


# ── Category inference ────────────────────────────────────────────────

_KEYWORDS: dict[str, list[str]] = {
    "sports":        ["nba","nfl","nhl","mlb","soccer","tennis","golf","ufc","mma",
                      "boxing","f1","nascar","ncaa","cricket","rugby","game","match",
                      "championship","league","season","playoff","super bowl"],
    "politics":      ["election","president","senate","congress","vote","democrat",
                      "republican","trump","biden","harris","governor","mayor","party",
                      "poll","approval","impeach","cabinet","ballot","primary"],
    "crypto":        ["bitcoin","btc","ethereum","eth","solana","sol","crypto","defi",
                      "nft","token","blockchain","coinbase","binance","doge","xrp",
                      "altcoin","stablecoin","web3","layer"],
    "finance":       ["fed","interest rate","inflation","gdp","stock","nasdaq","s&p",
                      "dow","recession","economy","earnings","ipo","merger","cpi",
                      "acquisition","yield","bonds"],
    "geopolitics":   ["war","ukraine","russia","china","taiwan","nato","sanction",
                      "nuclear","missile","ceasefire","peace","diplomat","treaty",
                      "invasion","conflict","military"],
    "science/tech":  ["climate","temperature","nasa","spacex","asteroid","ai","gpt",
                      "openai","tech","apple","google","microsoft","amazon","model",
                      "chatgpt","llm"],
    "entertainment": ["oscar","grammy","emmy","award","box office","movie","album",
                      "chart","celebrity","actor","singer","halftime","grammy"],
}

def _infer_category(text: str) -> str:
    t = text.lower()
    for cat, kws in _KEYWORDS.items():
        if any(k in t for k in kws):
            return cat
    return "other"


# ── Data models ───────────────────────────────────────────────────────

@dataclass
class WalletProfile:
    address:               str
    display_name:          str
    net_pnl:               float
    win_rate:              float
    unique_markets:        int
    closed_markets:        int
    profit_factor:         float
    avg_trade_size_usdc:   float
    freq_per_week:         float
    top_categories:        list[tuple[str, int]]
    consistency_score:     float
    biggest_win:           float
    biggest_loss:          float
    open_positions:        int
    open_value:            float
    last_trade_at:         Optional[str]
    leaderboard_rank:      int


# ── API fetchers ──────────────────────────────────────────────────────

_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Origin":   "https://polymarket.com",
    "Referer":  "https://polymarket.com/leaderboard",
}


async def _fetch_leaderboard(client: httpx.AsyncClient) -> list[dict]:
    """
    Try every known source for a wallet list, in priority order:
      1. Multiple data/gamma API paths
      2. polymarket.com/api/leaderboard (their Next.js handler)
      3. polymarket.com/leaderboard Next.js embedded page data
      4. Global data-api activity feed (finds any addresses present)
      5. seeds.txt — manually pasted addresses as the final fallback
    """
    # ── 1. Known API endpoints ────────────────────────────────────────
    candidates = [
        f"{DATA_API}/rankings?limit={SCAN_LIMIT}&offset=0",
        f"{DATA_API}/leaderboard?limit={SCAN_LIMIT}",
        f"{DATA_API}/profiles?limit={SCAN_LIMIT}&sortBy=pnl&order=desc",
        f"{GAMMA_API}/leaderboard?limit={SCAN_LIMIT}",
        f"https://polymarket.com/api/leaderboard?limit={SCAN_LIMIT}",
    ]
    for url in candidates:
        try:
            r = await client.get(url, timeout=15.0, headers=_BROWSER_HEADERS)
            print(f"[scanner] {url.split('?')[0].split('/')[-2:][-1]} → {r.status_code}")
            if r.status_code == 200:
                data = r.json()
                entries = data if isinstance(data, list) else (
                    data.get("data") or data.get("results") or data.get("traders") or []
                )
                if entries and isinstance(entries[0], dict):
                    print(f"[scanner] Got {len(entries)} entries, keys: {list(entries[0].keys())[:8]}")
                    return entries
        except Exception as e:
            print(f"[scanner] → error: {e}")

    # ── 2. Next.js embedded page data ────────────────────────────────
    print("[scanner] Trying polymarket.com page scrape…")
    try:
        import re, json as _json
        r = await client.get("https://polymarket.com/leaderboard",
                             headers=_BROWSER_HEADERS, timeout=20.0)
        print(f"[scanner] page scrape → {r.status_code}")
        if r.status_code == 200:
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',
                          r.text, re.DOTALL)
            if m:
                nd = _json.loads(m.group(1))
                props = nd.get("props", {}).get("pageProps", {})
                print(f"[scanner] pageProps keys: {list(props.keys())[:10]}")
                for key in ("leaderboard", "traders", "rankings", "users", "data"):
                    if isinstance(props.get(key), list) and props[key]:
                        print(f"[scanner] Found {len(props[key])} entries at pageProps.{key}")
                        return props[key]
    except Exception as e:
        print(f"[scanner] page scrape error: {e}")

    # ── 3. Global activity feed ───────────────────────────────────────
    print("[scanner] Trying global activity feed…")
    entries = await _discover_from_activity(client)
    if entries:
        return entries

    # ── 4. Authenticated CLOB trade discovery ────────────────────────
    if _API_KEY:
        print("[scanner] Trying authenticated CLOB trade discovery…")
        entries = await _discover_from_clob_trades(client)
        if entries:
            return entries
    else:
        print("[scanner] No POLY_API_KEY set — skipping authenticated CLOB discovery")

    # ── 5. seeds.txt — manual fallback ───────────────────────────────
    seeds_path = Path("seeds.txt")
    if seeds_path.exists():
        addrs = [line.strip() for line in seeds_path.read_text().splitlines()
                 if line.strip().startswith("0x")]
        if addrs:
            print(f"[scanner] Loaded {len(addrs)} addresses from seeds.txt")
            return [{"address": a, "pnl": 0.0, "rank": i + 1, "name": a[:10] + "…"}
                    for i, a in enumerate(addrs)]

    print("[scanner] ⚠  No wallet source found. "
          "Create seeds.txt with one wallet address per line, "
          "or add POLY_API_KEY to .env for authenticated CLOB access.")
    return []


async def _discover_from_clob_trades(client: httpx.AsyncClient) -> list[dict]:
    """
    Fetch the top-volume markets from Gamma, then pull their CLOB trade history
    using L1 auth to collect unique wallet addresses.
    """
    # Get top markets
    try:
        r = await client.get(
            f"{GAMMA_API}/markets",
            params={"active": "true", "closed": "false",
                    "order": "volume24hr", "ascending": "false", "limit": 50},
            timeout=15.0,
        )
        raw = r.json()
        markets = raw if isinstance(raw, list) else raw.get("markets", raw.get("data", []))
        print(f"[scanner] CLOB discovery: {len(markets)} markets from Gamma")
    except Exception as e:
        print(f"[scanner] Gamma error: {e}")
        return []

    wallet_trades: dict[str, int] = defaultdict(int)

    async def _trades_for_market(market: dict) -> None:
        # Token ID lives in tokens[0].token_id or clobTokenIds[0]
        tokens = market.get("tokens") or market.get("clobTokenIds") or []
        if isinstance(tokens, list) and tokens:
            first = tokens[0]
            token_id = (first.get("token_id") or first.get("tokenId")
                        if isinstance(first, dict) else str(first))
        else:
            token_id = market.get("conditionId") or market.get("id") or ""
        if not token_id:
            return
        path = f"/trades?market={token_id}&limit=500"
        try:
            r = await client.get(
                CLOB_API + path,
                headers=_clob_headers("GET", path),
                timeout=12.0,
            )
            if r.status_code != 200:
                return
            data = r.json()
            trades = data if isinstance(data, list) else data.get("data", [])
            for t in trades:
                for key in ("maker_address", "makerAddress", "maker",
                            "taker_address", "takerAddress", "taker"):
                    addr = str(t.get(key) or "")
                    if addr.startswith("0x"):
                        wallet_trades[addr] += 1
        except Exception:
            pass

    sem = asyncio.Semaphore(10)
    async def _bounded(m):
        async with sem:
            await _trades_for_market(m)

    await asyncio.gather(*[_bounded(m) for m in markets[:30]])
    ranked = sorted(wallet_trades.items(), key=lambda x: x[1], reverse=True)
    print(f"[scanner] CLOB discovery: found {len(ranked)} unique wallets")
    return [
        {"address": addr, "pnl": 0.0, "rank": i + 1, "name": addr[:10] + "…"}
        for i, (addr, _) in enumerate(ranked[:SCAN_LIMIT])
    ]


async def _discover_from_activity(client: httpx.AsyncClient) -> list[dict]:
    """Query the data-api activity feed without a user filter to harvest addresses."""
    for url in [f"{DATA_API}/activity?limit=500", f"{DATA_API}/trades?limit=500",
                f"{GAMMA_API}/activity?limit=500"]:
        try:
            r = await client.get(url, timeout=15.0, headers=_BROWSER_HEADERS)
            print(f"[scanner] {url.split('?')[0].split('/')[-1]} → {r.status_code}")
            if r.status_code != 200:
                continue
            data = r.json()
            entries = data if isinstance(data, list) else (data.get("data") or [])
            if not entries:
                continue
            print(f"[scanner] activity keys: {list(entries[0].keys())[:10]}")
            addresses: set[str] = set()
            for e in entries:
                for key in ("proxyWallet", "user", "address", "maker",
                            "taker", "wallet", "transactor"):
                    addr = str(e.get(key) or "")
                    if addr.startswith("0x"):
                        addresses.add(addr)
                        break
            if addresses:
                print(f"[scanner] Discovered {len(addresses)} wallets from activity feed")
                return [{"address": a, "pnl": 0.0, "rank": i + 1}
                        for i, a in enumerate(sorted(addresses))]
        except Exception as e:
            print(f"[scanner] activity error: {e}")
    return []



MAX_ACTIVITY_OFFSET = 3000   # data-api returns 400 beyond this

async def _fetch_activity(client: httpx.AsyncClient, address: str) -> list[dict]:
    results = []
    offset = 0
    limit = 500
    while offset <= MAX_ACTIVITY_OFFSET:
        try:
            r = await client.get(
                f"{DATA_API}/activity",
                params={"user": address, "limit": limit, "offset": offset},
                timeout=20.0,
            )
            if r.status_code == 400:
                break   # hit the API's offset ceiling — stop cleanly
            r.raise_for_status()
            page = r.json()
            if isinstance(page, dict):
                page = page.get("data", [])
            if not page:
                break
            results.extend(page)
            if len(page) < limit:
                break
            offset += limit
        except Exception as e:
            print(f"[scanner] activity error {address[:10]}: {e}")
            break
    return results


async def _fetch_positions(client: httpx.AsyncClient, address: str) -> list[dict]:
    try:
        r = await client.get(
            f"{DATA_API}/positions",
            params={"user": address, "limit": 100, "sizeThreshold": "0"},
            timeout=15.0,
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else data.get("data", [])
    except Exception:
        return []


# ── Wallet analysis ───────────────────────────────────────────────────

def _analyze(rank_entry: dict, activity: list[dict], positions: list[dict]) -> Optional[WalletProfile]:
    address      = rank_entry.get("address") or rank_entry.get("proxyWallet") or ""
    display_name = rank_entry.get("name") or rank_entry.get("pseudonym") or address[:10] + "…"
    net_pnl      = float(rank_entry.get("pnl") or rank_entry.get("profit") or 0)
    rank         = int(rank_entry.get("rank") or 0)

    # Track per-market P&L by grouping buys vs sells/redeems
    market_invested: dict[str, float] = defaultdict(float)
    market_received: dict[str, float] = defaultdict(float)
    market_category: dict[str, str]   = {}
    categories:      dict[str, int]   = defaultdict(int)
    timestamps:      list[int]        = []
    total_invested   = 0.0

    for item in activity:
        itype  = (item.get("type") or "").lower()
        side   = (item.get("side") or item.get("outcome") or "").upper()
        market = (item.get("market") or item.get("conditionId") or
                  item.get("marketId") or "")
        usdc   = float(item.get("usdcSize") or item.get("size") or
                       item.get("amount") or 0)
        slug   = (item.get("slug") or item.get("eventSlug") or "")
        title  = (item.get("title") or item.get("question") or "")
        ts_raw = item.get("timestamp") or item.get("createdAt") or 0

        # Normalise timestamp to int epoch seconds
        if isinstance(ts_raw, str):
            try:
                ts = int(datetime.fromisoformat(ts_raw.rstrip("Z")).replace(
                    tzinfo=timezone.utc).timestamp())
            except Exception:
                ts = 0
        else:
            ts = int(ts_raw or 0)
        if ts > 0:
            timestamps.append(ts)

        cat = _infer_category(f"{slug} {title}")
        if market:
            market_category[market] = cat
        categories[cat] += 1

        if "trade" in itype:
            if side == "BUY" or side == "BID":
                market_invested[market] += usdc
                total_invested += usdc
            else:
                market_received[market] += usdc
        elif "redeem" in itype or "settle" in itype:
            # Explicit cashPnl if the API provides it
            cash_pnl = float(item.get("cashPnl") or item.get("pnl") or 0)
            if cash_pnl:
                market_received[market] += market_invested.get(market, 0) + cash_pnl
            else:
                market_received[market] += usdc

    unique_markets = len(set(list(market_invested.keys()) + list(market_received.keys())))
    if unique_markets < MIN_UNIQUE_MARKETS:
        return None

    # Per-market outcomes
    all_markets = set(market_invested) | set(market_received)
    pnls = []
    for m in all_markets:
        inv = market_invested.get(m, 0)
        rec = market_received.get(m, 0)
        if rec > 0:                      # closed/redeemed
            pnls.append(rec - inv)

    closed_count  = len(pnls)
    wins          = [p for p in pnls if p > 0]
    losses        = [p for p in pnls if p <= 0]
    win_rate      = len(wins) / closed_count if closed_count > 0 else 0.5
    gross_profit  = sum(wins)
    gross_loss    = abs(sum(losses)) or 1e-9
    profit_factor = gross_profit / gross_loss

    if win_rate < MIN_WIN_RATE or profit_factor < MIN_PROFIT_FACTOR:
        return None

    avg_size = total_invested / unique_markets if unique_markets > 0 else 0

    # Trade frequency
    freq_per_week = 0.0
    if len(timestamps) >= 2:
        ts_sorted  = sorted(timestamps)
        span_weeks = (ts_sorted[-1] - ts_sorted[0]) / (7 * 86400)
        freq_per_week = round(len(timestamps) / max(span_weeks, 1.0), 2)

    top_cats = sorted(categories.items(), key=lambda x: x[1], reverse=True)[:5]

    # Consistency score:  win_rate² × min(pf, 5) × log(markets)
    # Rewards win rate quadratically, caps profit factor so one lucky run
    # doesn't dominate, and rewards breadth via log of market count.
    consistency_score = round(
        (win_rate ** 2) * min(profit_factor, 5.0) * math.log(1 + unique_markets) * 10,
        2,
    )

    biggest_win  = max(pnls) if pnls else 0.0
    biggest_loss = min(pnls) if pnls else 0.0

    last_ts = None
    if timestamps:
        last_ts = datetime.fromtimestamp(max(timestamps), tz=timezone.utc).isoformat()

    # Open positions
    open_count = 0
    open_value = 0.0
    for pos in positions:
        size  = float(pos.get("size") or pos.get("quantity") or 0)
        price = float(pos.get("price") or pos.get("currentPrice") or 0)
        if size > 0:
            open_count += 1
            open_value += size * price

    return WalletProfile(
        address             = address,
        display_name        = display_name,
        net_pnl             = round(net_pnl, 2),
        win_rate            = round(win_rate, 4),
        unique_markets      = unique_markets,
        closed_markets      = closed_count,
        profit_factor       = round(profit_factor, 3),
        avg_trade_size_usdc = round(avg_size, 2),
        freq_per_week       = freq_per_week,
        top_categories      = top_cats,
        consistency_score   = consistency_score,
        biggest_win         = round(biggest_win, 2),
        biggest_loss        = round(biggest_loss, 2),
        open_positions      = open_count,
        open_value          = round(open_value, 2),
        last_trade_at       = last_ts,
        leaderboard_rank    = rank,
    )


# ── Main scan ─────────────────────────────────────────────────────────

async def run_scan(status_callback=None) -> list[dict]:
    """
    Full scan: leaderboard → per-wallet activity+positions → filter → score → top N.
    Returns a list of dicts (JSON-serialisable WalletProfile fields).
    """
    def _status(msg: str):
        print(f"[scanner] {msg}")
        if status_callback:
            status_callback(msg)

    limits = httpx.Limits(max_connections=CONCURRENCY, max_keepalive_connections=CONCURRENCY)
    async with httpx.AsyncClient(limits=limits) as client:
        _status("Fetching leaderboard…")
        leaderboard = await _fetch_leaderboard(client)
        if not leaderboard:
            _status("Leaderboard returned nothing — API may be down")
            return []

        _status(f"Leaderboard: {len(leaderboard)} wallets. Fetching activity…")

        sem = asyncio.Semaphore(CONCURRENCY)
        profiles: list[WalletProfile] = []
        lock = asyncio.Lock()
        done = 0

        async def _process(rank_entry: dict, idx: int):
            nonlocal done
            address = (rank_entry.get("address") or
                       rank_entry.get("proxyWallet") or "")
            if not address:
                return
            async with sem:
                activity  = await _fetch_activity(client, address)
                positions = await _fetch_positions(client, address)

            profile = _analyze(rank_entry, activity, positions)
            async with lock:
                done += 1
                if profile:
                    profiles.append(profile)
                if done % 50 == 0:
                    _status(f"  {done}/{len(leaderboard)} scanned, "
                            f"{len(profiles)} consistent so far…")

        await asyncio.gather(*[_process(e, i) for i, e in enumerate(leaderboard)])

        # Sort by consistency score descending, take top N
        profiles.sort(key=lambda p: p.consistency_score, reverse=True)
        top = profiles[:TOP_N]

        _status(f"Scan complete: {len(profiles)} consistent wallets found, "
                f"returning top {len(top)}")

        return [
            {
                "address":            p.address,
                "display_name":       p.display_name,
                "net_pnl":            p.net_pnl,
                "win_rate":           p.win_rate,
                "unique_markets":     p.unique_markets,
                "closed_markets":     p.closed_markets,
                "profit_factor":      p.profit_factor,
                "avg_trade_size":     p.avg_trade_size_usdc,
                "freq_per_week":      p.freq_per_week,
                "top_categories":     p.top_categories,
                "consistency_score":  p.consistency_score,
                "biggest_win":        p.biggest_win,
                "biggest_loss":       p.biggest_loss,
                "open_positions":     p.open_positions,
                "open_value":         p.open_value,
                "last_trade_at":      p.last_trade_at,
                "leaderboard_rank":   p.leaderboard_rank,
            }
            for p in top
        ]
