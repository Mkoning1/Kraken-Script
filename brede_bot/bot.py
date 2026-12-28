"""Brede bot: het hele potje in één munt, gekozen uit alle bruikbare euromunten op Kraken.

    python -m brede_bot.bot                 bekijken, zonder sleutels en zonder orders
    python -m brede_bot.bot --controleer    sleutels lezen en Kraken orders laten keuren, niets uitvoeren
    python -m brede_bot.bot --live          echt handelen (vereist ook BREDE_BOT_LIVE=ja)

De meelopende stop staat als order op Kraken en werkt dus ook als GitHub niet draait. De bot bewaart geen
eigen administratie: hij rekent zijn potje uit met de orders waarvan het order-id met "brd-" begint.
"""
import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

from trend_v2 import kraken

from .strategie import (BTC_KAARSEN, KOSTEN, NOODSTOP, STOP, Kaars, breekt_uit, bruikbaar, btc_stijgt,
                        helft_verkopen, naar_beneden, omzet)

BEGIN = 1798416000                 # 28-12-2026: eerdere orders kunnen niet van deze bot zijn
KAARS = 30 * 60
BTC_KAARS = 4 * 3600
VAN_DE_TOP = D("0.97")             # verder onder de top van 24 uur: geen uitbraak meer, dus niet opvragen
MIN_INLEG, MAX_INLEG = 10, 20
MAX_SPREAD = D("1.01")
MARGE_KOOP = D("0.005")
MARGE_VERKOOP = D("0.03")          # verkopen moet lukken; de order krijgt gewoon de beste biedprijs
MAX_POGINGEN = 3                   # aankopen per kaars
VOORVOEGSEL = "brd-"
OUDE_BOT = Path(__file__).resolve().parent.parent / "config.json"


class Stop(RuntimeError):
    """Iets klopt niet. Niet handelen en de run laten mislukken, zodat het opvalt."""


# --- markt -------------------------------------------------------------------------------------------

def haal_markten():
    """Alle paren in euro, op naam. Ook paren die nu dicht zijn, want de bot kan er een bezitten."""
    markten = {}
    for sleutel, p in kraken.openbaar("AssetPairs").items():
        if p["quote"] == "ZEUR" and "wsname" in p:
            markten[p["altname"]] = {
                "sleutel": sleutel, "munt": p["wsname"].split("/")[0], "open": p["status"] == "online",
                "min": D(p["ordermin"]), "stap": D(1).scaleb(-p["lot_decimals"]), "tik": D(p["tick_size"]),
                "bezit": p["base"]}
    return markten


def koers(paar, markt):
    boek = kraken.openbaar("Ticker", pair=paar)[markt["sleutel"]]
    bied, laat = D(boek["b"][0]), D(boek["a"][0])
    if not 0 < bied <= laat:
        raise Stop(f"{paar}: vreemde koers")
    return bied, laat


def kaarsen(paar, markt, lengte=KAARS):
    """Koersen per kaars. De laatste is meestal de kaars die nog loopt."""
    rijen = kraken.openbaar("OHLC", pair=paar, interval=lengte // 60)[markt["sleutel"]]
    return [Kaars(int(r[0]), float(r[2]), float(r[4]), float(r[5]) * float(r[6])) for r in rijen]


def laatste_kaars(nu):
    return int(nu) // KAARS * KAARS - KAARS


def bitcoin_in_de_weg(markten, nu):
    """Houdt het Bitcoin-filter kopen tegen? Nooit als het filter uit staat."""
    if not BTC_KAARSEN:
        return False
    # Met de lopende kaars erbij, zodat de laatste koers meetelt.
    btc = kaarsen("XBTEUR", markten["XBTEUR"], BTC_KAARS)
    if not btc or btc[-1].begin + 2 * BTC_KAARS <= nu:
        raise Stop("De koersen van Bitcoin zijn niet actueel")
    return not btc_stijgt(btc, BTC_KAARSEN)


def zoek_uitbraken(markten, potje_eur, nu):
    """Alle munten die nu uitbreken, de meest verhandelde eerst."""
    namen = {m["sleutel"]: paar for paar, m in markten.items() if m["open"] and bruikbaar(m["munt"])}
    gevonden, bekeken = [], 0
    for sleutel, boek in kraken.openbaar("Ticker").items():
        paar = namen.get(sleutel)
        if paar is None:
            continue
        bied, laat = D(boek["b"][0]), D(boek["a"][0])
        if not 0 < bied <= laat or laat / bied > MAX_SPREAD or koopbaar(potje_eur, laat, markten[paar]) == 0:
            continue
        if laat < D(boek["h"][1]) * VAN_DE_TOP:
            continue
        time.sleep(1)                      # Kraken staat ongeveer één aanvraag per seconde toe
        rij = [k for k in kaarsen(paar, markten[paar]) if k.begin + KAARS <= nu]
        bekeken += 1
        if rij and rij[-1].begin == laatste_kaars(nu) and breekt_uit(rij):
            gevonden.append((omzet(rij), paar, D(str(rij[-1].slot))))
    print(f"{len(namen)} munten vergeleken, {bekeken} dicht bij hun top, {len(gevonden)} breken uit")
    return [(paar, slot) for _, paar, slot in sorted(gevonden, reverse=True)]


def koopbaar(eur, laat, markt):
    """Hoeveel er met dit bedrag te koop is, ook op de slechtste toegestane prijs. 0 als dat te weinig is."""
    aantal = naar_beneden(eur / (laat * (1 + MARGE_KOOP) * (1 + KOSTEN)), markt["stap"])
    return aantal if aantal >= markt["min"] else D(0)


def genoeg_aanbod(paar, markt, aantal, grens):
    boek = kraken.openbaar("Depth", pair=paar, count=100)[markt["sleutel"]]
    return sum(D(hoeveel) for prijs, hoeveel, _ in boek["asks"] if D(prijs) <= grens) >= aantal


# --- eigen administratie, afgeleid van de orders op Kraken -------------------------------------------

def eigen_orders():
    """Alle orders van deze bot. Open orders eerst: wat ondertussen sluit, staat daarna bij gesloten."""
    orders = {}
    for order in kraken.lees("OpenOrders")["open"].values():
        if (order.get("cl_ord_id") or "").startswith(VOORVOEGSEL):
            orders[order["cl_ord_id"]] = {**order, "open": True}
    cursor = None
    while True:
        extra = {"cursor": cursor} if cursor else {}
        antwoord = kraken.lees("ClosedOrders", start=BEGIN, with_cursor=True, **extra)
        for order in antwoord["closed"].values():
            if (order.get("cl_ord_id") or "").startswith(VOORVOEGSEL):
                orders[order["cl_ord_id"]] = {**order, "open": False}
        cursor = (antwoord.get("cursor") or {}).get("next")
        if not cursor:
            return orders


def soort(ident):
    """b = koop, w = winst veiligstellen, s = stop op Kraken, n = noodstop, u = stop geweigerd."""
    return ident[16] if len(ident) > 16 else ident[14]


def potje(orders, inleg):
    """Geeft (euro's, bezit per paar)."""
    eur, bezit = D(inleg), {}
    for order in orders.values():
        paar, aantal = order["descr"]["pair"], D(order["vol_exec"])
        teken = 1 if order["descr"]["type"] == "buy" else -1
        bezit[paar] = bezit.get(paar, D(0)) + teken * aantal
        eur -= teken * D(order["cost"]) + D(order["fee"])
    if eur < 0 or any(v < 0 for v in bezit.values()):
        raise Stop("De eigen orders op Kraken tellen niet op; kijk dit eerst na")
    return eur, {paar: v for paar, v in bezit.items() if v}


def positie(bezit, markten):
    """Het ene paar dat de bot bezit, of None. Restjes onder de minimale order tellen niet mee."""
    paren = [paar for paar, v in bezit.items() if paar in markten and v >= markten[paar]["min"]]
    if len(paren) > 1:
        raise Stop(f"De bot heeft meer dan één munt: {', '.join(paren)}")
    return paren[0] if paren else None


def saldo():
    """Saldo per munt, inclusief het deel dat Kraken zelf in Earn (.F) heeft gezet."""
    som = {}
    for naam, waarde in kraken.lees("Balance").items():
        naam = naam.removesuffix(".F")
        naam = "ZEUR" if naam == "EUR" else naam
        som[naam] = som.get(naam, D(0)) + D(waarde)
    return som


# --- orders ------------------------------------------------------------------------------------------

def nieuw_id(letter):
    return f"{VOORVOEGSEL}{datetime.now(timezone.utc):%y%m%d%H%M%S}{letter}"


def koop_id(nu, orders):
    """Vast per kaars, zodat een herhaalde run nooit twee keer koopt."""
    for poging in range(MAX_POGINGEN):
        ident = f"{VOORVOEGSEL}{datetime.fromtimestamp(laatste_kaars(nu) + KAARS, timezone.utc):%y%m%d%H%M}b{poging}"
        if ident not in orders:
            return ident
        if D(orders[ident]["vol_exec"]) > 0:
            return None
    return None


def maak_order(paar, markt, kant, aantal, prijs, ident):
    grens = prijs * (1 + MARGE_KOOP) if kant == "buy" else prijs * (1 - MARGE_VERKOOP)
    tot = datetime.now(timezone.utc) + timedelta(seconds=30)
    return {"pair": paar, "type": kant, "ordertype": "limit", "timeinforce": "IOC", "oflags": "fciq",
            "price": format(max(naar_beneden(grens, markt["tik"]), markt["tik"]), "f"),
            "volume": format(aantal, "f"), "cl_ord_id": ident, "deadline": tot.strftime("%Y-%m-%dT%H:%M:%SZ")}


def maak_stop(paar, aantal, ident):
    return {"pair": paar, "type": "sell", "ordertype": "trailing-stop", "price": f"+{STOP}%", "trigger": "last",
            "oflags": "fciq", "volume": format(aantal, "f"), "cl_ord_id": ident}


def wacht_op(ident, klaar):
    for _ in range(6):
        time.sleep(2)
        orders = eigen_orders()
        if ident in orders and klaar(orders[ident]):
            return orders
    raise Stop("Order verstuurd, maar niet teruggevonden. Kijk op Kraken voordat je iets herhaalt")


def handel(order):
    """Voer een directe order uit en geef alle orders terug zoals ze daarna op Kraken staan."""
    kraken.plaats(**order)
    orders = wacht_op(order["cl_ord_id"], lambda o: not o["open"])
    klaar = orders[order["cl_ord_id"]]
    print(f"{order['pair']}: {'gekocht' if order['type'] == 'buy' else 'verkocht'} voor € {D(klaar['cost']):.2f}, "
          f"kosten € {D(klaar['fee']):.2f}")
    return orders


def trek_stops_in(orders):
    for ident in [i for i, o in orders.items() if o["open"]]:
        try:
            kraken.annuleer(ident)
        except kraken.KrakenFout as fout:
            if "Unknown order" not in str(fout):
                raise                      # anders net uitgevoerd; de controle hieronder ziet dat
        orders = wacht_op(ident, lambda o: not o["open"])
    return orders


def zet_stop(paar, aantal):
    """Zet de stop op Kraken. Geeft False als Kraken hem blijvend weigert."""
    for poging in range(3):
        ident = nieuw_id("s")
        try:
            kraken.plaats(**maak_stop(paar, aantal, ident))
        except kraken.KrakenFout as fout:
            if any(s in str(fout) for s in ("Invalid nonce", "Rate limit")) and poging < 2:
                time.sleep(3)
                continue
            if any(s in str(fout) for s in ("Invalid nonce", "Rate limit", "Unavailable", "Busy", "Timeout")):
                raise                      # tijdelijk: de volgende run zet de stop alsnog
            print(f"{paar}: Kraken weigert de stop ({fout})")
            return False
        wacht_op(ident, lambda o: True)
        print(f"{paar}: stop staat op Kraken, {STOP}% onder de hoogste koers")
        return True


# --- de ronde ----------------------------------------------------------------------------------------

def beheer(paar, markt, orders, inleg):
    """Let op de munt die de bot bezit: noodstop, winst veiligstellen en de stop op zijn plek houden."""
    def stand():
        return potje(orders, inleg)[1].get(paar, D(0))

    def verkoop(aantal, letter):
        return handel(maak_order(paar, markt, "sell", aantal, bied, nieuw_id(letter)))

    bied, _ = koers(paar, markt)
    eur, bezit = potje(orders, inleg)
    print(f"In bezit: {paar}, potje € {eur + bezit[paar] * bied:.2f} van € {inleg} inleg")
    gestopt = any(soort(i) == "n" for i in orders)
    if gestopt or eur + bezit[paar] * bied <= inleg * NOODSTOP:
        print("NOODSTOP: het potje is te ver gedaald. De bot verkoopt alles en koopt niet meer.")
        orders = trek_stops_in(orders)
        if stand() >= markt["min"]:
            verkoop(stand(), "n")
        return

    koop = max((o for i, o in orders.items() if soort(i) == "b" and o["descr"]["pair"] == paar and D(o["vol_exec"])),
               key=lambda o: o["opentm"])
    gedaan = any(soort(i) == "w" and D(o["vol_exec"]) and o["opentm"] > koop["opentm"] for i, o in orders.items())
    aankoop = D(koop["cost"]) / D(koop["vol_exec"])
    if helft_verkopen(bezit[paar], aankoop, bied, gedaan, markt["min"], markt["stap"]):
        print(f"{paar} staat {(bied / aankoop - 1) * 100:.0f}% hoger: de helft gaat eruit")
        orders = trek_stops_in(orders)
        # Opnieuw uitrekenen, want de stop kan net zijn uitgevoerd.
        helft = helft_verkopen(stand(), aankoop, bied, gedaan, markt["min"], markt["stap"])
        if helft:
            orders = verkoop(helft, "w")

    if stand() < markt["min"]:
        return
    beschermd = sum(D(o["vol"]) - D(o["vol_exec"]) for o in orders.values() if o["open"])
    if beschermd == stand():
        return
    orders = trek_stops_in(orders)
    if stand() >= markt["min"] and not zet_stop(paar, stand()):
        verkoop(stand(), "u")
        raise Stop(f"{paar} is verkocht omdat Kraken geen stop toestaat. De bot koopt niet tot dit is nagekeken")


def bezwaar_tegen_kopen(orders, eur, rekening, inleg):
    if any(soort(i) == "n" for i in orders) or eur <= inleg * NOODSTOP:
        return "de noodstop is bereikt"
    if any(soort(i) == "u" for i in orders):
        return "Kraken weigerde eerder een stop; kijk dat eerst na"
    if rekening.get("ZEUR", D(0)) < eur:
        return "er staan te weinig euro's op Kraken"
    if json.loads(OUDE_BOT.read_text())["live"]["trading_enabled"]:
        return "de oude bot staat nog aan in config.json"
    return None


def koop(markten, orders, eur, rekening, nu):
    """Koop de meest verhandelde munt die uitbreekt. Geeft (paar, orders) of None."""
    if bitcoin_in_de_weg(markten, nu):
        print(f"Bitcoin staat onder het gemiddelde van {BTC_KAARSEN // 6} dagen: niet kopen")
        return None
    for paar, slot in zoek_uitbraken(markten, eur, nu):
        markt, ident = markten[paar], koop_id(nu, orders)
        if ident is None:
            return None
        if rekening.get(markt["bezit"], D(0)) >= markt["min"]:
            print(f"{paar}: overgeslagen, die munt heb je zelf al")
            continue
        bied, laat = koers(paar, markt)
        aantal = koopbaar(eur, laat, markt)
        if (not aantal or laat / bied > MAX_SPREAD or laat > slot * D("1.03")
                or not genoeg_aanbod(paar, markt, aantal, laat * (1 + MARGE_KOOP))):
            print(f"{paar}: overgeslagen, nu te duur of te weinig aanbod")
            continue
        try:
            orders = handel(maak_order(paar, markt, "buy", aantal, laat, ident))
        except kraken.KrakenFout as fout:
            print(f"{paar}: Kraken weigert de aankoop ({fout})")
            continue
        if D(orders[ident]["vol_exec"]):
            return paar, orders
    return None


def controleer(markten, bezwaar):
    """Laat Kraken een kleine koop en een stop keuren. Er wordt niets uitgevoerd."""
    paar = "XDGEUR"
    markt = markten[paar]
    _, laat = koers(paar, markt)
    kraken.plaats(**maak_order(paar, markt, "buy", markt["min"], laat, "brd-proef-b"), validate=True)
    print("Kraken keurt de koop-order goed, niets uitgevoerd")
    kraken.plaats(**maak_stop(paar, markt["min"], "brd-proef-s"), validate=True)
    print("Kraken keurt de meelopende stop goed, niets uitgevoerd")
    print("Klaar om te kopen" if bezwaar is None else f"Nog niet klaar om te kopen: {bezwaar}")


def ronde(inleg, stand="bekijken", nu=None):
    if not MIN_INLEG <= inleg <= MAX_INLEG:
        raise Stop(f"De inleg moet tussen € {MIN_INLEG} en € {MAX_INLEG} liggen")
    if stand == "live" and os.environ.get("BREDE_BOT_LIVE") != "ja":
        raise Stop("Live handelen staat uit (BREDE_BOT_LIVE is niet 'ja')")
    nu = nu or time.time()
    markten = haal_markten()

    if stand == "bekijken":
        if bitcoin_in_de_weg(markten, nu):
            print(f"Bitcoin staat onder het gemiddelde van {BTC_KAARSEN // 6} dagen: de bot zou nu niets kopen")
        else:
            print("Breekt nu uit:", next(iter(zoek_uitbraken(markten, D(inleg), nu)), ("niets",))[0])
        return

    orders = eigen_orders()
    eur, bezit = potje(orders, inleg)
    rekening = saldo()
    for paar, aantal in bezit.items():
        if paar not in markten:
            print(f"{paar} bestaat niet meer op Kraken; er staat nog {aantal} van de bot")
        elif rekening.get(markten[paar]["bezit"], D(0)) < aantal:
            raise Stop(f"Er staat minder {paar} op Kraken dan de bot heeft gekocht")
    bezwaar = bezwaar_tegen_kopen(orders, eur, rekening, inleg)
    paar = positie(bezit, markten)

    if stand == "controleren":
        controleer(markten, "de bot heeft al een munt" if paar else bezwaar)
    elif paar:
        beheer(paar, markten[paar], orders, inleg)
    else:
        trek_stops_in(orders)
        print(f"Geen munt in bezit, potje € {eur:.2f} van € {inleg} inleg")
        if bezwaar:
            print(f"Geen aankopen: {bezwaar}")
        else:
            gekocht = koop(markten, orders, eur, rekening, nu)
            if gekocht and positie(potje(gekocht[1], inleg)[1], markten):
                beheer(gekocht[0], markten[gekocht[0]], gekocht[1], inleg)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--inleg", type=D, default=D(10))
    keuze = cli.add_mutually_exclusive_group()
    keuze.add_argument("--live", dest="stand", action="store_const", const="live")
    keuze.add_argument("--controleer", dest="stand", action="store_const", const="controleren")
    args = cli.parse_args()
    ronde(args.inleg, args.stand or "bekijken")
