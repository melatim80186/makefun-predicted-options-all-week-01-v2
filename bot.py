#!/usr/bin/env python3
"""Harbor Gamma Sprint: one concentrated ATM QQQ 0DTE trade per session.

Each remaining NYSE session of the race (30 and 31 Dec 2026, 4 Jan 2027)
the bot waits until 10:00 ET, reads the sign of QQQ versus its previous
close, and buys that direction's at-the-money same-day-expiry option with
about 70% of equity in premium, in small clips.  It then takes profit
when the venue mark is 7% over average cost, stops out at a 48% mark
loss, or flattens at 15:50 ET, whichever comes first.  One round per
day, never a re-entry: with two near-flat splits already banked, the
score needs several winning splits, and a small take-profit barrier is
crossed far more often than a wide stop.  Positions from the earlier
iron-condor version of this agent are left completely untouched.

Live execution only; the sandbox entrypoint is main.py.  Configuration
comes from the environment: CT_API_KEY (predicted.gg agent key),
RACE_COMMIT8 (first 8 hex of the submitted commit, for order tags),
STATE_FILE (path of the JSON state file kept outside the repo).
"""

import datetime
import fcntl
import json
import math
import os
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
ET = ZoneInfo("America/New_York")
SESSION_DATES = {"2026-12-30", "2026-12-31", "2027-01-04"}
PREMIUM_FRACTION = 0.70
TAKE_PROFIT_MARK = 1.07
STOP_LOSS_MARK = 0.52
CLIP_CONTRACTS = 15
CLIPS_PER_TICK = 6
ENTRY_OPEN_MIN = 10 * 60
ENTRY_CLOSE_MIN = 11 * 60 + 30
FLATTEN_MIN = 15 * 60 + 50
DRY_RUN = os.environ.get("DRY_RUN") == "1"


def log(message):
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    print(f"[{stamp}] {message}", flush=True)


def curl_json(url, method="GET", body=None, authenticated=True):
    """One HTTP call through curl; returns (status, parsed_json_or_None).

    curl is used instead of urllib because the venue connection through
    this host's proxy truncates chunked urllib responses regularly.
    The API key travels in a curl config on stdin, never in argv.
    """
    config_lines = ['header = "User-Agent: Mozilla/5.0"']
    if authenticated:
        config_lines.append(
            'header = "Authorization: Bearer %s"' % os.environ["CT_API_KEY"]
        )
    args = ["curl", "-s", "-m", "25", "-K", "-", "-X", method,
            "-w", "\n%{http_code}"]
    if body is not None:
        config_lines.append('header = "Content-Type: application/json"')
        args += ["--data-binary", json.dumps(body)]
    args.append(url)
    proc = subprocess.run(args, input="\n".join(config_lines),
                          capture_output=True, text=True, timeout=40)
    text = proc.stdout
    if "\n" not in text:
        raise ConnectionError(f"empty response from {url}: {proc.stderr[:200]}")
    payload, _, status_text = text.rpartition("\n")
    try:
        status = int(status_text.strip())
    except ValueError:
        raise ConnectionError(f"bad status line from {url}: {status_text!r}")
    try:
        parsed = json.loads(payload) if payload.strip() else None
    except json.JSONDecodeError:
        parsed = None
    return status, parsed


def api_get(path, retries=4):
    last_error = None
    for attempt in range(retries):
        try:
            status, parsed = curl_json(API_BASE + path)
            if status == 200 and parsed is not None:
                return parsed
            last_error = RuntimeError(f"GET {path} -> {status} {parsed}")
        except Exception as exc:  # network truncation, timeout, ...
            last_error = exc
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"GET {path} failed after {retries} tries: {last_error}")


def yahoo_quote(symbol):
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           f"{symbol}?interval=5m&range=1d")
    status, parsed = curl_json(url, authenticated=False)
    if status != 200 or not parsed:
        raise RuntimeError(f"yahoo {symbol} -> {status}")
    meta = parsed["chart"]["result"][0]["meta"]
    return float(meta["regularMarketPrice"]), float(meta["chartPreviousClose"])


def normal_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def option_value(spot, strike, minutes_left, vol, is_call):
    """Black-Scholes on a trading-time clock (390 minutes per session)."""
    years = max(minutes_left, 1.0) / (252.0 * 390.0)
    root = vol * math.sqrt(years)
    d1 = (math.log(spot / strike) + 0.5 * vol * vol * years) / root
    d2 = d1 - root
    if is_call:
        return spot * normal_cdf(d1) - strike * normal_cdf(d2)
    return strike * normal_cdf(-d2) - spot * normal_cdf(-d1)


def load_state(path):
    if os.path.exists(path):
        with open(path) as handle:
            return json.load(handle)
    return {"n": 1000, "sessions": {}}


def save_state(path, state):
    tmp_path = path + ".tmp"
    with open(tmp_path, "w") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)
    os.replace(tmp_path, path)


def place_order(state, state_path, symbol, side, qty, limit_price):
    """Place one tagged limit order; the counter is saved before sending,
    so an unchanged counter after a crash proves no order was attempted.
    An ambiguous network failure is reconciled against the order list
    by client_order_id before anything is resent."""
    state["n"] += 1
    save_state(state_path, state)
    client_id = "mf1.%s.%d" % (os.environ["RACE_COMMIT8"], state["n"])
    body = {
        "client_order_id": client_id,
        "symbol": symbol,
        "asset_class": "option",
        "side": side,
        "type": "limit",
        "time_in_force": "day",
        "qty": str(qty),
        "limit_price": "%.2f" % limit_price,
    }
    if DRY_RUN:
        log(f"DRY order {body}")
        return {"status": "dry", "client_order_id": client_id}
    try:
        status, parsed = curl_json(API_BASE + "/v1/orders", "POST", body)
    except Exception as exc:
        log(f"order {client_id} ambiguous ({exc}); reconciling")
        time.sleep(3)
        orders = api_get("/v1/orders?limit=100").get("items", [])
        for order in orders:
            if order.get("client_order_id") == client_id:
                log(f"order {client_id} found as {order.get('status')}")
                return order
        raise RuntimeError(f"order {client_id} not found after failure")
    if status in (200, 201, 202) and parsed:
        order = parsed.get("order", parsed)
        log(f"order {client_id} {side} {qty} {symbol} @ {limit_price:.2f}"
            f" -> {order.get('status')}")
        return order
    log(f"order {client_id} refused {status}: {parsed}")
    return {"status": "refused", "http": status, "detail": parsed,
            "client_order_id": client_id}


def occ_symbol(day, is_call, strike):
    return "QQQ%s%s%08d" % (day.strftime("%y%m%d"),
                            "C" if is_call else "P", int(round(strike * 1000)))


def open_and_filled(orders, symbol, side):
    """Contracts already filled plus still-working, for one symbol/side."""
    total = 0.0
    for order in orders:
        if order.get("symbol") != symbol or order.get("side") != side:
            continue
        status = order.get("status")
        filled = float(order.get("filled_qty") or 0)
        if status in ("accepted", "partially_filled"):
            total += float(order.get("qty") or 0)
        elif status == "filled":
            total += filled
    return total


def refusal_reason(result):
    detail = result.get("detail") or {}
    inner = detail.get("details") or {}
    return str(inner.get("reason") or detail.get("code") or ""), inner


def run_tick():
    state_path = os.environ["STATE_FILE"]
    lock_handle = open(state_path + ".lock", "w")
    try:
        fcntl.flock(lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another tick holds the lock; skipping")
        return 0
    state = load_state(state_path)
    fake_now = os.environ.get("GAMMA_NOW_ISO")
    now = (datetime.datetime.fromisoformat(fake_now) if fake_now
           else datetime.datetime.now(ET))
    today = now.date().isoformat()
    minute = now.hour * 60 + now.minute
    if today not in SESSION_DATES:
        log(f"{today} is not a race session; idle")
        return 0
    if minute < 9 * 60 + 30 or minute >= 16 * 60 + 5:
        log(f"outside the regular session ({now:%H:%M} ET); idle")
        return 0

    session = state["sessions"].setdefault(today, {"phase": "waiting"})
    if session["phase"] == "done":
        log(f"{today} already done")
        return 0

    account = api_get("/v1/account")
    equity = float(account["equity"])
    positions = {p["symbol"]: p for p in api_get("/v1/positions")["items"]}
    orders = api_get("/v1/orders?limit=100").get("items", [])

    if "symbol" not in session:
        if minute < ENTRY_OPEN_MIN:
            log(f"waiting for the 10:00 ET entry read (equity {equity:.2f})")
            return 0
        if minute > ENTRY_CLOSE_MIN:
            session["phase"] = "done"
            save_state(state_path, state)
            log("entry window missed; no afternoon trade today")
            return 0
        spot, prev_close = yahoo_quote("QQQ")
        try:
            vxn, _ = yahoo_quote("%5EVXN")
            vol = min(max(vxn / 100.0, 0.13), 0.35)
        except Exception:
            vol = 0.20
        is_call = spot >= prev_close
        strike = float(round(spot))
        minutes_left = 16 * 60 - minute
        premium = option_value(spot, strike, minutes_left, vol, is_call)
        target = int(PREMIUM_FRACTION * equity / (premium * 100.0))
        session.update({
            "phase": "entry",
            "symbol": occ_symbol(now.date(), is_call, strike),
            "is_call": is_call,
            "strike": strike,
            "spot_at_read": spot,
            "prev_close": prev_close,
            "vol": vol,
            "premium_est": premium,
            "target_contracts": max(target, 0),
        })
        save_state(state_path, state)
        log(f"read: QQQ {spot:.2f} vs prev close {prev_close:.2f} -> "
            f"{'call' if is_call else 'put'} strike {strike:.0f}, "
            f"premium est {premium:.2f}, target {target} contracts, "
            f"equity {equity:.2f}")

    symbol = session["symbol"]
    position = positions.get(symbol)
    held = float(position["qty"]) if position else 0.0
    phase = session["phase"]

    if phase == "entry":
        if held > 0 and position:
            mark_now = float(position["mark_price"])
            avg_now = float(position["avg_cost"])
            if mark_now >= avg_now * TAKE_PROFIT_MARK or \
                    mark_now <= avg_now * STOP_LOSS_MARK:
                session["phase"] = "manage"
                save_state(state_path, state)
                log(f"entry cut short: mark {mark_now:.2f} avg {avg_now:.2f}")
                return 0
        committed = max(held, open_and_filled(orders, symbol, "buy"))
        remaining = int(session["target_contracts"] - committed)
        if remaining <= 0 or minute > ENTRY_CLOSE_MIN:
            session["phase"] = "manage" if held > 0 or committed > 0 else "done"
            save_state(state_path, state)
            log(f"entry finished: held {held:.0f}, committed {committed:.0f}")
            return 0
        spot, _ = yahoo_quote("QQQ")
        premium = option_value(spot, session["strike"], 16 * 60 - minute,
                               session["vol"], session["is_call"])
        limit_price = round(premium * 1.30 + 0.05, 2)
        for _ in range(CLIPS_PER_TICK):
            if remaining <= 0:
                break
            qty = min(CLIP_CONTRACTS, remaining)
            result = place_order(state, state_path, symbol, "buy",
                                 qty, limit_price)
            if result.get("status") == "refused":
                reason, inner = refusal_reason(result)
                log(f"buy clip refused ({reason}) {inner}; pausing entry")
                break
            remaining -= qty
        return 0

    if held <= 0:
        if phase in ("manage", "exit"):
            session["phase"] = "done"
            save_state(state_path, state)
            log(f"{symbol} flat; session done (equity {equity:.2f})")
        return 0

    mark = float(position["mark_price"])
    avg_cost = float(position["avg_cost"])
    if phase == "manage":
        reason = None
        if mark >= avg_cost * TAKE_PROFIT_MARK:
            reason = "take-profit"
        elif mark <= avg_cost * STOP_LOSS_MARK:
            reason = "stop-loss"
        elif minute >= FLATTEN_MIN:
            reason = "time-exit"
        if reason is None:
            log(f"holding {held:.0f} {symbol} mark {mark:.2f} "
                f"avg {avg_cost:.2f} ({(mark / avg_cost - 1) * 100:+.1f}%)")
            return 0
        session["phase"] = "exit"
        session["exit_reason"] = reason
        save_state(state_path, state)
        log(f"{reason}: mark {mark:.2f} avg {avg_cost:.2f}; selling")
        phase = "exit"

    if phase == "exit":
        working = sum(
            float(o.get("qty") or 0) - float(o.get("filled_qty") or 0)
            for o in orders
            if o.get("symbol") == symbol and o.get("side") == "sell"
            and o.get("status") in ("accepted", "partially_filled"))
        to_sell = int(held - max(working, 0.0))
        if to_sell <= 0:
            log(f"exit working: held {held:.0f}, sell orders open")
            return 0
        limit_price = 0.01 if minute >= 15 * 60 + 58 \
            else max(round(mark * 0.85, 2), 0.01)
        for _ in range(CLIPS_PER_TICK + 2):
            if to_sell <= 0:
                break
            qty = min(CLIP_CONTRACTS, to_sell)
            result = place_order(state, state_path, symbol, "sell",
                                 qty, limit_price)
            if result.get("status") == "refused":
                reason, inner = refusal_reason(result)
                log(f"sell clip refused ({reason}) {inner}; retry next tick")
                break
            to_sell -= qty
        return 0
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run_tick())
    except Exception as exc:
        log(f"tick failed: {type(exc).__name__}: {exc}")
        sys.exit(1)
