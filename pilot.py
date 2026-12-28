"""One EUR spot breakout per explicitly armed session. Python 3.11+."""
import argparse
import base64
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timezone
from decimal import Decimal as D
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request

PAIRS = ("XBTEUR", "ETHEUR", "SOLEUR", "XRPEUR", "ADAEUR", "XDGEUR")
BASE = "https://api.kraken.com"
FEE = D("0.008")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(path, data=None, headers=None):
    req = Request(BASE + path, data, headers or {})
    with build_opener(NoRedirect()).open(req, timeout=12) as res:
        reply = json.load(res)
    if reply["error"]:
        raise RuntimeError("Kraken rejected request. Check account before restarting.")
    return reply["result"]


def public(method, **params):
    return request("/0/public/" + method + "?" + urlencode(params))


def private(method, **params):
    path = "/0/private/" + method
    nonce = time.time_ns() // 1000
    body = json.dumps(dict(nonce=nonce, **params), separators=(",", ":")).encode()
    digest = hashlib.sha256(str(nonce).encode() + body).digest()
    secret = base64.b64decode(os.environ["PILOT_SECRET"], validate=True)
    sig = hmac.new(secret, path.encode() + digest, hashlib.sha512).digest()
    return request(path, body, {"Content-Type": "application/json",
                                "API-Key": os.environ["PILOT_KEY"],
                                "API-Sign": base64.b64encode(sig).decode()})


def breakout(rows, now):
    # Last candle has not closed. Reject delayed or incomplete data.
    rows = rows[-14:]
    if len(rows) != 14 or int(rows[-1][0]) != now // 900 * 900:
        return None
    if any(int(b[0]) - int(a[0]) != 900 for a, b in zip(rows, rows[1:])):
        return None
    history, last = rows[:-2], rows[-2]
    high = max(D(c[2]) for c in history)
    avg = sum(D(c[6]) for c in history) / 12
    close = D(last[4])
    if high > 0 and close > high and avg > 0 and D(last[6]) >= avg * 2:
        return close / high - 1, high, close


def floor_step(value, step):
    return (value // step) * step


def bracket(pair, bid, ask, budget):
    if not 10 <= budget <= 20 or not 0 < bid <= ask or ask / bid > D("1.003"):
        return None
    if pair["status"] != "online" or pair["altname"] not in PAIRS:
        return None
    tick = D(pair["tick_size"])
    if ask % tick:
        return None
    volume = floor_step(budget * D(".95") / ask, D(1).scaleb(-pair["lot_decimals"]))
    stop = floor_step(ask * D(".95"), tick)
    target = floor_step(ask * D("1.10"), tick)
    if not 0 < stop < bid <= ask < target or volume < D(pair["ordermin"]):
        return None
    if stop * volume < D(pair["costmin"]) or ask * volume * (1 + FEE) > budget:
        return None

    def leg(side, kind, price):
        return dict(pair=pair["altname"], volume=format(volume, "f"),
                    type=side, ordertype=kind, price=format(price, "f"))

    buy = leg("buy", "limit", ask)
    buy.update(timeinforce="IOC", oflags="fciq")
    return dict(group_type="bracket", primary_order=buy,
                orders=[leg("sell", "take-profit", target), leg("sell", "stop-loss", stop)])


def scan(budget):
    pairs = public("AssetPairs", pair=",".join(PAIRS))
    candidates = []
    for key, pair in pairs.items():
        name = pair["altname"]
        if name not in PAIRS or pair["status"] != "online":
            continue
        time.sleep(1.1)
        data = public("OHLC", pair=name, interval=15)
        signal = breakout(data[key], int(time.time()))
        if signal:
            candidates.append((*signal, key))
        print(name, "breakout" if signal else "no signal", flush=True)
    for _, high, close, key in sorted(candidates, reverse=True):
        time.sleep(1.1)
        book = public("Ticker", pair=pairs[key]["altname"])[key]
        bid, ask = D(book["b"][0]), D(book["a"][0])
        order = bracket(pairs[key], bid, ask, budget)
        if order and bid > high and ask <= close * D("1.01"):
            return order


def check_account(budget):
    cash = private("Balance")
    if D(cash.get("ZEUR", "0")) < budget or any(D(v) for k, v in cash.items() if k != "ZEUR"):
        raise RuntimeError("Use an isolated EUR-only balance with sufficient funds.")
    if private("OpenOrders")["open"]:
        raise RuntimeError("Existing orders. Stopping.")
    if private("ClosedOrders", start=int(time.time()) - 86400)["count"]:
        raise RuntimeError("Cooldown: closed orders in last 24 hours.")


def session(budget, live=False, rounds=1):
    if not 10 <= budget <= 20 or not 1 <= rounds <= 12:
        raise ValueError("Invalid budget or session length")
    if live:
        if os.environ.get("PILOT_ARM") != "ONE-BRACKET" or os.getenv("GITHUB_RUN_ATTEMPT","1") != "1":
            raise RuntimeError("Live not armed or rerun blocked.")
        check_account(budget)
    for i in range(rounds):
        if i:
            time.sleep(905 - time.time() % 900)
        start = time.time()
        order = scan(budget)
        if order is None:
            continue
        if not live:
            print(json.dumps(order))
            return
        check_account(budget)
        now = time.time()
        if now - start > 60 or start // 900 != now // 900:
            raise RuntimeError("Stale scan")
        deadline = datetime.fromtimestamp(now + 12, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        # Never retry a submission, even on timeout or a missing group ID.
        result = private("AddGroup", deadline=deadline, **order)
        if not result.get("group_id"):
            raise RuntimeError("Unknown group state. Inspect Kraken.")
        print("Group accepted. Verify fills and exits on Kraken.")
        return
    print("No eligible entry.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--budget", type=int, default=10)
    cli.add_argument("--rounds", type=int, default=1)
    cli.add_argument("--live", action="store_true")
    args = cli.parse_args()
    session(D(args.budget), args.live, args.rounds)
