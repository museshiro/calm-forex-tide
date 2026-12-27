#!/usr/bin/env python3
"""Calm Forex Tide: conservative forex momentum bot for predicted.gg.

The model only scores each pair (fast/slow EMA gap normalised by recent
volatility). Every brake lives in plain code outside the model: gross
exposure cap, per-pair notional, take-profit / stop-loss, a daily loss
brake, a profit lock, a per-pair cooldown, a weekend/holiday flatten,
and permission not to trade when the score is weak. Scoring is MPPM
gamma=10, which punishes variance hard, so sizes stay small.
"""
import gzip
import json
import math
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

API = os.environ.get("CT_API_URL", "https://api.predicted.gg").rstrip("/")
API_KEY = os.environ["CT_API_KEY"]
COMMIT8 = os.environ.get("RACE_COMMIT8") or os.environ.get("COMMIT8", "00000000")
DEADLINE = os.environ.get("RACE_DEADLINE") or os.environ.get(
    "DEADLINE_UTC", "2027-01-04T22:00:00Z")
STATE_FILE = (os.environ.get("BOT_STATE") or os.environ.get("STATE_FILE")
              or os.environ.get("STATE_PATH", "state-fx01.json"))
NY = ZoneInfo("America/New_York")

# venue symbol -> Kraken public ticker pair (prices only; orders go to predicted.gg)
PAIRS = {
    "EUR-USD.KRAKEN": "EURUSD",
    "GBP-USD.KRAKEN": "GBPUSD",
    "AUD-USD.KRAKEN": "AUDUSD",
    "USD-CAD.KRAKEN": "USDCAD",
    "USD-CHF.KRAKEN": "USDCHF",
}
POLL_SECONDS = 60
WARMUP = 12
ENTRY_SCORE = 0.55
NOTIONAL = 2500.0          # USD per pair
GROSS_CAP = 7500.0         # USD total exposure
MAX_POSITIONS = 3
TAKE_PROFIT = 0.0025       # +0.25% on position value
STOP_LOSS = -0.0018        # -0.18%
DAILY_BRAKE = -120.0       # USD day PnL: flatten + halt entries that NY day
PROFIT_LOCK = 180.0        # USD day PnL: flatten + halt entries that NY day
MAX_ENTRIES_DAY = 6
COOLDOWN_SECONDS = 1800


def log(msg):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {msg}", flush=True)


def http_json(method, path, payload=None, auth=True, attempts=3, base=None):
    url = (base or API) + path
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json", "Accept-Encoding": "gzip"}
    if auth:
        headers["Authorization"] = "Bearer " + API_KEY
    last = None
    for i in range(attempts):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return resp.status, json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                return e.code, json.loads(body)
            except Exception:
                return e.code, {"raw": body.decode(errors="replace")[:300]}
        except Exception as e:  # IncompleteRead, remote closed, timeouts
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"{method} {path} failed after {attempts} tries: {last}")


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"seq": 0, "fills": 0, "day": None, "day_start_equity": None,
                "entries_today": 0, "halted_day": None, "cooldown_until": {},
                "history": {}}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_FILE)


def deadline_dt():
    return datetime.fromisoformat(DEADLINE.replace("Z", "+00:00"))


def market_open(now_utc):
    """Forex hours in New York time, incl. the New Year closure in the kit."""
    ny = now_utc.astimezone(NY)
    # Closed Thu Dec 31 17:00 NY -> Sun Jan 3 17:00 NY (New Year + weekend).
    if datetime(2026, 12, 31, 17, 0, tzinfo=NY) <= ny < datetime(2027, 1, 3, 17, 0, tzinfo=NY):
        return False
    wd = ny.weekday()  # Mon=0 .. Sun=6
    minutes = ny.hour * 60 + ny.minute
    if wd == 5:  # Saturday
        return False
    if wd == 6 and minutes < 17 * 60:  # Sunday before 17:00
        return False
    if wd == 4 and minutes >= 17 * 60:  # Friday after 17:00
        return False
    if 16 * 60 + 55 <= minutes < 17 * 60 + 15:  # daily rollover pause
        return False
    return True


def flatten_window(now_utc):
    """Flatten before the long closure and before the race deadline."""
    if now_utc >= deadline_dt() - timedelta(minutes=30):
        return True
    ny = now_utc.astimezone(NY)
    close = datetime(2026, 12, 31, 17, 0, tzinfo=NY)
    return close - timedelta(minutes=30) <= ny < close


def fetch_prices():
    pairs = ",".join(PAIRS.values())
    _, doc = http_json("GET", f"/0/public/Ticker?pair={pairs}",
                       auth=False, base="https://api.kraken.com")
    result = doc.get("result", {})
    prices = {}
    for symbol, kraken_pair in PAIRS.items():
        row = None
        for key, val in result.items():
            if key.replace("Z", "") == kraken_pair or key == kraken_pair:
                row = val
                break
        if row:
            prices[symbol] = float(row["c"][0])
    return prices


def fetch_instruments():
    _, doc = http_json("GET", "/v1/instruments?asset_class=fx")
    out = {}
    for item in doc.get("items", []):
        if item.get("tradable"):
            out[item["symbol"]] = item
    return out


def positions_map():
    _, doc = http_json("GET", "/v1/positions")
    items = doc.get("items")
    if items is None:
        items = doc.get("positions", [])
    out = {}
    for p in items:
        qty = float(p.get("qty", 0))
        if qty != 0:
            out[p["symbol"]] = {
                "qty": qty,
                "avg_cost": float(p.get("avg_cost") or p.get("avg_entry_price") or 0),
                "market_value": float(p.get("market_value", 0)),
                "unrealized_pnl": float(p.get("unrealized_pnl", 0)),
            }
    return out


def ema(values, span):
    k = 2.0 / (span + 1)
    acc = values[0]
    for v in values[1:]:
        acc = v * k + acc * (1 - k)
    return acc


def score(history):
    """EMA gap in units of recent per-step volatility; 0 when unsure."""
    if len(history) < WARMUP:
        return 0.0
    logs = [math.log(p) for p in history[-40:]]
    rets = [logs[i] - logs[i - 1] for i in range(1, len(logs))]
    if len(rets) < 5:
        return 0.0
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    vol = math.sqrt(var)
    if vol <= 0:
        return 0.0
    gap = ema(logs, 5) - ema(logs, 20)
    return gap / (vol * math.sqrt(5))


def floor_qty(qty, increment):
    if increment <= 0:
        return qty
    return math.floor(qty / increment) * increment


def place(state, symbol, side, qty, instruments):
    inst = instruments.get(symbol, {})
    increment = float(inst.get("qty_increment", 0) or 0)
    min_qty = float(inst.get("min_qty", 0) or 0)
    qty = floor_qty(abs(qty), increment)
    if qty <= 0 or qty < min_qty:
        log(f"skip {symbol} {side}: qty {qty} below min {min_qty}")
        return False
    state["seq"] += 1
    order = {
        "client_order_id": f"mf1.{COMMIT8}.{state['seq']}",
        "symbol": symbol,
        "asset_class": "fx",
        "side": side,
        "qty": ("%.8f" % qty).rstrip("0").rstrip("."),
        "type": "market",
        "time_in_force": "gtc",
    }
    status, doc = http_json("POST", "/v1/orders", order, attempts=2)
    if status in (200, 201, 202):
        state["fills"] += 1
        log(f"order {side} {symbol} qty={order['qty']} tag={order['client_order_id']} status={status}")
        return True
    log(f"order refused {side} {symbol} qty={order['qty']} status={status} {str(doc)[:200]}")
    return False


def cycle(state):
    now = datetime.now(timezone.utc)
    ny_day = now.astimezone(NY).strftime("%Y-%m-%d")
    _, account = http_json("GET", "/v1/account")
    equity = float(account.get("equity", 0))
    if state["day"] != ny_day:
        state.update(day=ny_day, day_start_equity=equity, entries_today=0)
    day_pnl = equity - float(state["day_start_equity"] or equity)
    positions = positions_map()
    exposure = sum(abs(p["market_value"]) for p in positions.values())
    log(f"equity={equity:.2f} day_pnl={day_pnl:.2f} held={len(positions)} "
        f"exposure={exposure:.0f} fills={state['fills']}")

    if not market_open(now):
        log("market closed; waiting")
        return

    prices = fetch_prices()
    for symbol, price in prices.items():
        hist = state["history"].setdefault(symbol, [])
        hist.append(price)
        del hist[:-60]

    instruments = fetch_instruments()
    tradable = [s for s in PAIRS if s in instruments and s in prices]
    if not tradable:
        log("no tradable fx pairs listed; waiting")
        return

    # Fail-safe: venue shows holdings our parser cannot see -> no new entries.
    venue_value = abs(float(account.get("long_market_value", 0))) + \
        abs(float(account.get("short_market_value", 0)))
    blind = venue_value > 100 and not positions
    if blind:
        log(f"WARN blind parser: venue value {venue_value:.0f} but no positions parsed; skipping entries")

    brake = day_pnl <= DAILY_BRAKE or day_pnl >= PROFIT_LOCK
    if brake and state["halted_day"] != ny_day:
        state["halted_day"] = ny_day
        log(f"daily brake/profit-lock: day_pnl={day_pnl:.2f}; flattening, halt entries today")

    must_flatten = brake or flatten_window(now)

    # Exits first: TP/SL, signal flip, brake, closure/deadline flatten.
    for symbol, pos in list(positions.items()):
        if symbol not in PAIRS:
            continue
        pnl_pct = pos["unrealized_pnl"] / abs(pos["market_value"]) if pos["market_value"] else 0.0
        s = score(state["history"].get(symbol, []))
        flip = (pos["qty"] > 0 and s <= -ENTRY_SCORE) or (pos["qty"] < 0 and s >= ENTRY_SCORE)
        if must_flatten or pnl_pct >= TAKE_PROFIT or pnl_pct <= STOP_LOSS or flip:
            side = "sell" if pos["qty"] > 0 else "buy"
            if place(state, symbol, side, abs(pos["qty"]), instruments):
                state["cooldown_until"][symbol] = time.time() + COOLDOWN_SECONDS
                positions.pop(symbol, None)
    if must_flatten or blind or state["halted_day"] == ny_day:
        return
    if state["entries_today"] >= MAX_ENTRIES_DAY:
        return

    # Entries: strongest scores first, small size, hard caps.
    ranked = sorted(tradable, key=lambda s: -abs(score(state["history"].get(s, []))))
    for symbol in ranked:
        if len(positions) >= MAX_POSITIONS:
            break
        if symbol in positions:
            continue
        if time.time() < state["cooldown_until"].get(symbol, 0):
            continue
        s = score(state["history"].get(symbol, []))
        if abs(s) < ENTRY_SCORE:
            continue  # permission not to trade
        if exposure + NOTIONAL > GROSS_CAP:
            break
        price = prices[symbol]
        base_is_usd = symbol.startswith("USD-")
        qty = NOTIONAL if base_is_usd else NOTIONAL / price
        side = "buy" if s > 0 else "sell"
        log(f"signal {symbol} score={s:.2f} price={price} -> {side}")
        if place(state, symbol, side, qty, instruments):
            state["entries_today"] += 1
            exposure += NOTIONAL
            positions[symbol] = {"qty": qty if side == "buy" else -qty}


def main():
    state = load_state()
    log(f"Calm Forex Tide live commit8={COMMIT8} deadline={DEADLINE} pairs={list(PAIRS)}")
    while True:
        try:
            cycle(state)
        except Exception as e:
            log(f"cycle error (retry next poll): {type(e).__name__}: {e}")
        save_state(state)
        if datetime.now(timezone.utc) >= deadline_dt() + timedelta(minutes=30):
            log("past deadline; stopping")
            return
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
