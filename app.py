"""
Polymarket Wallet Tracker — FastAPI backend.

Serves the dashboard HTML and exposes:
  GET  /api/wallets              — top 50 consistent wallets (cached, refreshed every 5 min)
  GET  /api/status               — scan status and last-updated time
  POST /api/scan                 — manually trigger a wallet rescan
  GET  /api/copy-list            — current copy stack with profiles
  POST /api/copy-list/{addr}     — add wallet to copy stack
  DEL  /api/copy-list/{addr}     — remove wallet from copy stack
  GET  /api/copy-account         — paper account summary + trade list
  POST /api/copy-account/reset   — reset paper account to $100

Run:
    uvicorn app:app --port 8001
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from scanner    import run_scan
from copy_trader import (
    load_account, save_account, run_monitor, account_summary,
    _empty_account, STATE_FILE as COPY_ACCOUNT_FILE,
)

STATE_DIR    = Path("state")
WALLETS_FILE = STATE_DIR / "wallets.json"
COPY_FILE    = STATE_DIR / "copy_list.json"

RESCAN_EVERY  = 300   # wallet scanner interval (5 min)
MONITOR_EVERY = 60    # copy trading monitor interval (60 s)

STATE_DIR.mkdir(exist_ok=True)

app = FastAPI(title="Polymarket Wallet Tracker")

# ── In-memory state ───────────────────────────────────────────────────
_wallets:     list[dict] = []
_last_scan:   str        = "never"
_scan_status: str        = "idle"
_copy_list:   set[str]   = set()
_copy_account: dict      = {}
_scan_lock    = asyncio.Lock()


def _load_state():
    global _wallets, _copy_list, _copy_account
    if WALLETS_FILE.exists():
        try:
            _wallets = json.loads(WALLETS_FILE.read_text())
        except Exception:
            pass
    if COPY_FILE.exists():
        try:
            _copy_list = set(json.loads(COPY_FILE.read_text()))
        except Exception:
            pass
    _copy_account = load_account()


def _save_wallets():
    WALLETS_FILE.write_text(json.dumps(_wallets, indent=2))


def _save_copy_list():
    COPY_FILE.write_text(json.dumps(sorted(_copy_list)))


async def _do_scan():
    global _wallets, _last_scan, _scan_status
    async with _scan_lock:
        _scan_status = "scanning"
        try:
            result = await run_scan()
            if result:
                _wallets = result
                _save_wallets()
            _last_scan   = datetime.now(timezone.utc).isoformat()
            _scan_status = "idle"
        except Exception as e:
            _scan_status = f"error: {e}"
            print(f"[app] scan error: {e}")


async def _background_scan_loop():
    while True:
        if not _wallets:
            await _do_scan()
        await asyncio.sleep(RESCAN_EVERY)
        await _do_scan()


async def _background_copy_loop():
    """Poll copy-stack wallets for new trades every 60 s."""
    while True:
        await asyncio.sleep(MONITOR_EVERY)
        if _copy_list:
            try:
                await run_monitor(_copy_list, _wallets, _copy_account)
            except Exception as e:
                print(f"[app] copy monitor error: {e}")


@app.on_event("startup")
async def startup():
    _load_state()
    asyncio.create_task(_background_scan_loop())
    asyncio.create_task(_background_copy_loop())


# ── Routes ────────────────────────────────────────────────────────────

@app.get("/")
async def index():
    return FileResponse("dashboard.html")


@app.get("/api/wallets")
async def get_wallets():
    return JSONResponse({
        "wallets":     _wallets,
        "last_scan":   _last_scan,
        "scan_status": _scan_status,
        "copy_list":   sorted(_copy_list),
    })


@app.get("/api/status")
async def get_status():
    return {
        "scan_status":  _scan_status,
        "last_scan":    _last_scan,
        "wallet_count": len(_wallets),
    }


@app.post("/api/scan")
async def trigger_scan():
    if _scan_status == "scanning":
        raise HTTPException(409, "Scan already in progress")
    asyncio.create_task(_do_scan())
    return {"message": "Scan started"}


@app.get("/api/copy-list")
async def get_copy_list():
    profiles = [w for w in _wallets if w["address"] in _copy_list]
    return {"copy_list": sorted(_copy_list), "profiles": profiles}


@app.post("/api/copy-list/{address}")
async def add_to_copy_list(address: str):
    _copy_list.add(address)
    _save_copy_list()
    return {"status": "added", "address": address}


@app.delete("/api/copy-list/{address}")
async def remove_from_copy_list(address: str):
    _copy_list.discard(address)
    _save_copy_list()
    return {"status": "removed", "address": address}


@app.get("/api/copy-account")
async def get_copy_account():
    return JSONResponse(account_summary(_copy_account))


@app.post("/api/copy-account/reset")
async def reset_copy_account():
    global _copy_account
    _copy_account = _empty_account()
    save_account(_copy_account)
    return {"status": "reset", "balance": 100.0}
