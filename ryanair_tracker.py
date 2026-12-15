#!/usr/bin/env python3
"""
Ryanair price tracker -> phone push notifications (via ntfy.sh).

Tracks:  DUB -> VNO on 2027-07-19   and   KUN -> DUB on 2027-07-26
Alerts:  any price drop, or any flight that gets a discount flag.

Setup:   pip install requests
Run:     NTFY_TOPIC=your-secret-topic python3 ryanair_tracker.py
Test:    NTFY_TOPIC=your-secret-topic python3 ryanair_tracker.py --test
Once:    python3 ryanair_tracker.py --once   (used by the GitHub Actions workflow)
"""
import json, os, random, sys, time
from datetime import datetime
import requests

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "CHANGE-ME-long-random-string")
CHECK_EVERY = 300  # seconds between checks (plus a little jitter)
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")
FLIGHTS = [
    {"name": "Dublin to Vilnius", "origin": "DUB", "dest": "VNO", "date": "2027-07-19"},
    {"name": "Kaunas to Dublin", "origin": "KUN", "dest": "DUB", "date": "2027-07-26"},
]
URL = "https://www.ryanair.com/api/booking/v4/en-ie/availability"

S = requests.Session()
S.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
    "Accept-Language": "en-IE,en;q=0.9",
    "Referer": "https://www.ryanair.com/ie/en",
})


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def notify(title, body, priority="high"):
    try:
        requests.post(
            f"https://ntfy.sh/{NTFY_TOPIC}",
            data=body.encode("utf-8"),
            headers={"Title": title, "Priority": priority, "Tags": "airplane,moneybag"},
            timeout=15,
        )
        log(f"NOTIFIED: {title} | {body}")
    except Exception as e:
        log(f"Notification failed: {e}")


def fetch(f):
    """Uses Ryanair's public fare-finder API (less protected than the booking API)."""
    params = {
        "departureAirportIataCode": f["origin"],
        "arrivalAirportIataCode": f["dest"],
        "outboundDepartureDateFrom": f["date"],
        "outboundDepartureDateTo": f["date"],
        "market": "en-ie", "language": "en", "currency": "EUR",
        "limit": 50, "offset": 0,
    }
    r = S.get("https://www.ryanair.com/api/farfnd/v4/oneWayFares", params=params, timeout=30)
    r.raise_for_status()
    out = []
    for fare in r.json().get("fares", []):
        o = fare.get("outbound") or {}
        if o.get("soldOut") or o.get("unavailable") or not o.get("price"):
            continue
        price = float(o["price"]["value"])
        prev = (o.get("previousPrice") or {}).get("value")  # Ryanair's own "was" price
        discount = prev is not None and float(prev) > price
        out.append({
            "id": (o.get("flightNumber") or o.get("flightKey") or "?").replace(" ", ""),
            "price": price,
            "discount": discount,
            "pct": round((float(prev) - price) / float(prev) * 100) if discount else 0,
            "time": (o.get("departureDate") or "")[11:16],
            "cur": o["price"].get("currencyCode", "EUR"),
        })
    return out


def load():
    try:
        with open(STATE_FILE) as fh:
            return json.load(fh)
    except Exception:
        return {}


def save(state):
    with open(STATE_FILE, "w") as fh:
        json.dump(state, fh, indent=2)


def check(f, state):
    for fl in fetch(f):
        key = f"{f['origin']}-{f['dest']}-{f['date']}-{fl['id']}"
        prev = state.get(key)
        label = f"{f['name']} {f['date']} ({fl['id']} {fl['time']})"
        sym = fl["cur"]
        log(f"{label}: {fl['price']:.2f} {sym}" + (f" [DISCOUNT {fl['pct']}%]" if fl["discount"] else ""))
        if prev:
            if fl["price"] < prev["price"]:
                notify("Ryanair price DROP",
                       f"{label}\n{prev['price']:.2f} -> {fl['price']:.2f} {sym} "
                       f"(-{prev['price'] - fl['price']:.2f})")
            if fl["discount"] and not prev["discount"]:
                notify("Ryanair DISCOUNT available",
                       f"{label}\nNow {fl['price']:.2f} {sym}, {fl['pct']}% off")
        elif fl["discount"]:
            notify("Ryanair DISCOUNT available",
                   f"{label}\n{fl['price']:.2f} {sym}, {fl['pct']}% off")
        state[key] = {"price": fl["price"], "discount": fl["discount"]}


def run_once():
    """Single pass for GitHub Actions; failure count is kept in state.json."""
    state = load()
    blocked = False
    for f in FLIGHTS:
        try:
            check(f, state)
        except Exception as e:
            blocked = True
            log(f"Check failed for {f['name']}: {e}")
        time.sleep(random.uniform(2, 5))
    fails = 0 if not blocked else state.get("_fails", 0) + 1
    state["_fails"] = fails
    if fails == 12:  # ~1 hour of failures at a 5 min schedule
        notify("Ryanair tracker is blocked", "Prices are NOT being checked. Ryanair is refusing requests.", "default")
    save(state)


def main():
    if "--once" in sys.argv:
        return run_once()
    if "--test" in sys.argv:
        notify("Ryanair tracker test", "If you see this, phone alerts work.", "default")
        return
    state, fails = load(), 0
    notify("Ryanair tracker started", "Watching DUB-VNO 19 Jul and KUN-DUB 26 Jul.", "low")
    while True:
        for f in FLIGHTS:
            try:
                check(f, state)
                save(state)
                fails = 0
            except Exception as e:
                fails += 1
                log(f"Check failed for {f['name']}: {e}")
                if fails == 6:
                    notify("Ryanair tracker is blocked",
                           f"Repeated failures ({e}). Prices are NOT being checked.", "default")
            time.sleep(random.uniform(2, 6))
        time.sleep(CHECK_EVERY + random.uniform(0, 30))


if __name__ == "__main__":
    main()
