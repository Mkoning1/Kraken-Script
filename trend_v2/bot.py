"""Trend-V2: controleert dagelijks en handelt hooguit wekelijks in BTC en ETH.

    python -m trend_v2.bot                 bekijken, zonder sleutels en zonder orders
    python -m trend_v2.bot --controleer    sleutels lezen en Kraken een order laten keuren, niets uitvoeren
    python -m trend_v2.bot --live          echt handelen (vereist ook TREND_V2_LIVE=ja)

De bot bewaart geen eigen administratie. Hij rekent zijn potje elke keer opnieuw uit met de orders op
Kraken waarvan het order-id met "tv2-" begint. Andere bezittingen op het account verkoopt hij nooit.
"""
import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

from . import kraken
from .strategie import DAGEN, MARGE, MUNTEN, Potje, besluit, boven_trend, naar_beneden

BEGIN = 1798416000        # 28-12-2026: eerdere orders kunnen niet van deze bot zijn
DAG = 86400
MIN_INLEG, MAX_INLEG = 10, 20
MAX_POGINGEN = 3          # per munt, per kant, per week (kopen) of per dag (verkopen)
OUDE_BOT = Path(__file__).resolve().parent.parent / "config.json"


class Stop(RuntimeError):
    """Iets klopt niet. Niet handelen en de run laten mislukken, zodat het opvalt."""


def peildag(nu):
    """Begin van de laatste zondag (UTC) die helemaal voorbij is."""
    vandaag = int(nu) // DAG * DAG
    weekdag = datetime.fromtimestamp(vandaag, timezone.utc).weekday()   # maandag = 0
    return vandaag - (weekdag + 1) * DAG


def slotkoersen(rijen, tot_en_met):
    """De laatste 100 slotkoersen t/m de peildag. Gaten of ontbrekende dagen zijn een fout."""
    rijen = [r for r in rijen if int(r[0]) <= tot_en_met][-DAGEN:]
    if len(rijen) < DAGEN or int(rijen[-1][0]) != tot_en_met:
        raise Stop("Dagkoersen van Kraken zijn niet compleet")
    if any(int(b[0]) - int(a[0]) != DAG for a, b in zip(rijen, rijen[1:])):
        raise Stop("Er zit een gat in de dagkoersen van Kraken")
    return [D(r[4]) for r in rijen]


def markt(nu):
    paren = {p["altname"]: (k, p) for k, p in kraken.openbaar("AssetPairs", pair=",".join(MUNTEN.values())).items()}
    regels, trend, bied, laat = {}, {}, {}, {}
    for m, naam in MUNTEN.items():
        sleutel, p = paren[naam]
        if p["status"] != "online":
            raise Stop(f"{naam} is nu niet verhandelbaar")
        regels[m] = {"min": D(p["ordermin"]), "stap": D(1).scaleb(-p["lot_decimals"]),
                     "tik": D(p["tick_size"]), "bezit": p["base"]}
        trend[m] = boven_trend(slotkoersen(kraken.openbaar("OHLC", pair=naam, interval=1440)[sleutel], peildag(nu)))
        boek = kraken.openbaar("Ticker", pair=naam)[sleutel]
        bied[m], laat[m] = D(boek["b"][0]), D(boek["a"][0])
        if not 0 < bied[m] <= laat[m] or laat[m] / bied[m] > D("1.005"):
            raise Stop(f"{naam}: vreemde koers of te groot verschil tussen bied- en laatprijs")
    return regels, trend, bied, laat


def eigen_orders():
    orders, cursor = {}, None
    while True:
        extra = {"cursor": cursor} if cursor else {}
        antwoord = kraken.lees("ClosedOrders", start=BEGIN, with_cursor=True, **extra)
        for order in antwoord["closed"].values():
            if (order.get("cl_ord_id") or "").startswith("tv2-"):
                orders[order["cl_ord_id"]] = order
        cursor = (antwoord.get("cursor") or {}).get("next")
        if not cursor:
            return orders


def bereken_potje(orders, inleg):
    potje = Potje(inleg, inleg)
    codes = {naam: m for m, naam in MUNTEN.items()}
    for order in orders.values():
        aantal, bedrag, kosten = D(order["vol_exec"]), D(order["cost"]), D(order["fee"])
        m = codes[order["descr"]["pair"]]
        if order["descr"]["type"] == "buy":
            potje.munt[m] += aantal
            potje.eur -= bedrag + kosten
        else:
            potje.munt[m] -= aantal
            potje.eur += bedrag - kosten
        potje.kosten += kosten
    if potje.eur < 0 or min(potje.munt.values()) < 0:
        raise Stop("De eigen orders op Kraken tellen niet op; kijk dit eerst na")
    return potje


def controleer_account(potje, regels):
    """Vergelijk het potje met het echte saldo. Geeft terug of kopen veilig is, en zo niet waarom."""
    saldo = {k: D(v) for k, v in kraken.lees("Balance").items()}
    if any((o.get("cl_ord_id") or "").startswith("tv2-") for o in kraken.lees("OpenOrders")["open"].values()):
        raise Stop("Er staat nog een eigen order open op Kraken")
    for m in MUNTEN:
        echt = saldo.get(regels[m]["bezit"], D(0))
        if echt < potje.munt[m]:
            raise Stop(f"Er staat minder {MUNTEN[m]} op Kraken dan de bot heeft gekocht")
        if echt - potje.munt[m] >= regels[m]["min"]:
            return f"er staat {MUNTEN[m]} op het account die niet van deze bot is"
    if saldo.get("ZEUR", D(0)) < potje.eur:
        return "er staan te weinig vrije euro's op Kraken"
    if json.loads(OUDE_BOT.read_text())["live"]["trading_enabled"]:
        return "de oude bot staat nog aan in config.json"
    return None


def was_noodstop(orders):
    """Een noodstop is blijvend: hij is te herkennen aan de n in het order-id."""
    return any(ident[-2] == "n" for ident in orders)


def order_id(nu, m, kant, orders, noodstop=False):
    """Kopen telt per week, verkopen per dag. Zo kan een herhaalde run nooit dubbel kopen."""
    letter = "n" if noodstop else kant[0]
    datum = datetime.fromtimestamp(peildag(nu) if kant == "buy" else nu, timezone.utc)
    for poging in range(MAX_POGINGEN):
        ident = f"tv2-{datum:%y%m%d}-{m}{letter}{poging}"
        if ident not in orders:
            return ident
        if kant == "buy" and D(orders[ident]["vol_exec"]) > 0:
            return None
    return None


def maak_order(m, kant, aantal, regels, bied, laat, ident, nu):
    tik = regels[m]["tik"]
    prijs = naar_beneden(laat[m] * (1 + MARGE), tik) if kant == "buy" else naar_beneden(bied[m] * (1 - MARGE), tik)
    tot = datetime.fromtimestamp(nu, timezone.utc) + timedelta(seconds=30)
    return {"pair": MUNTEN[m], "type": kant, "ordertype": "limit", "timeinforce": "IOC", "oflags": "fciq",
            "price": format(prijs, "f"), "volume": format(aantal, "f"), "cl_ord_id": ident,
            "deadline": tot.strftime("%Y-%m-%dT%H:%M:%SZ")}


def voer_uit(order):
    kraken.plaats(**order)
    for _ in range(6):
        time.sleep(2)
        klaar = eigen_orders().get(order["cl_ord_id"])
        if klaar:
            return klaar
    raise Stop("Order verstuurd, maar niet teruggevonden. Kijk op Kraken voordat je iets herhaalt")


def toon(potje, trend, prijs):
    for m, naam in MUNTEN.items():
        print(f"{naam}: {'boven' if trend[m] else 'onder'} het gemiddelde van {DAGEN} dagen")
    print(f"Potje: € {potje.waarde(prijs):.2f} van € {potje.inleg} inleg, betaalde kosten € {potje.kosten:.2f}")


def ronde(inleg, stand="bekijken", nu=None):
    if not MIN_INLEG <= inleg <= MAX_INLEG:
        raise Stop(f"De inleg moet tussen € {MIN_INLEG} en € {MAX_INLEG} liggen")
    if stand == "live" and os.environ.get("TREND_V2_LIVE") != "ja":
        raise Stop("Live handelen staat uit (TREND_V2_LIVE is niet 'ja')")
    nu = nu or time.time()
    regels, trend, bied, laat = markt(nu)

    if stand == "bekijken":
        potje = Potje(inleg, inleg)
        toon(potje, trend, bied)
        print("Met een leeg potje zou de bot nu:", besluit(potje, trend, laat, regels)[0] or "niets doen")
        return

    orders = eigen_orders()
    potje = bereken_potje(orders, inleg)
    bezwaar = controleer_account(potje, regels)

    if stand == "controleren":
        toon(potje, trend, bied)
        for m in MUNTEN:
            proef = maak_order(m, "buy", regels[m]["min"], regels, bied, laat, f"tv2-proef-{m}", time.time())
            kraken.plaats(**proef, validate=True)
            print(f"{MUNTEN[m]}: Kraken keurt de order goed, niets uitgevoerd")
        print("Klaar om te kopen" if bezwaar is None else f"Nog niet klaar om te kopen: {bezwaar}")
        return

    # Waardeer op de biedprijs: dat is wat verkopen nu oplevert.
    gestopt = was_noodstop(orders)
    plan, noodstop = besluit(potje, dict.fromkeys(MUNTEN, False) if gestopt else trend, bied, regels,
                             kopen_mag=bezwaar is None)
    noodstop = noodstop or gestopt
    if noodstop:
        print("NOODSTOP: het potje is te ver gedaald. De bot verkoopt alles en koopt niet meer.")
    elif bezwaar:
        print(f"Geen aankopen: {bezwaar}")
    for m, kant, aantal in plan:
        ident = order_id(nu, m, kant, orders, noodstop)
        if ident is None:
            print(f"{MUNTEN[m]}: maximum aantal pogingen bereikt, volgende periode verder")
            continue
        klaar = voer_uit(maak_order(m, kant, aantal, regels, bied, laat, ident, time.time()))
        print(f"{MUNTEN[m]}: {'gekocht' if kant == 'buy' else 'verkocht'} voor € {D(klaar['cost']):.2f}, "
              f"kosten € {D(klaar['fee']):.2f}")
    if not plan:
        print("Niets te doen")
    toon(bereken_potje(eigen_orders(), inleg) if plan else potje, trend, bied)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--inleg", type=D, default=D(10))
    keuze = cli.add_mutually_exclusive_group()
    keuze.add_argument("--live", dest="stand", action="store_const", const="live")
    keuze.add_argument("--controleer", dest="stand", action="store_const", const="controleren")
    args = cli.parse_args()
    ronde(args.inleg, args.stand or "bekijken")
