"""Speelt de echte beslisregels van de bot na op oude dagkoersen.

    python -m trend_v2.naspelen

Gebruikt de openbare eurokoersen van Binance, omdat Kraken maar twee jaar dagkoersen geeft.
Beslist op de slotkoers van zondag en handelt een dag later. De noodstop wordt elke dag gecontroleerd.
"""
import json
from datetime import datetime, timezone
from decimal import Decimal as D
from urllib.request import urlopen

from .strategie import DAGEN, KOSTEN, MUNTEN, Potje, besluit, boven_trend

DAG = 86400
VERSCHIL = D("0.0005")    # koersverschil per order, boven op de kosten
REGELS = {"B": {"min": D("0.00006"), "stap": D("0.00000001")}, "E": {"min": D("0.002"), "stap": D("0.00000001")}}


def haal(symbool):
    koers, vanaf = {}, 0
    while True:
        adres = f"https://data-api.binance.vision/api/v3/klines?symbol={symbool}&interval=1d&limit=1000&startTime={vanaf}"
        with urlopen(adres, timeout=20) as r:
            rijen = json.load(r)
        koers.update({r[0] // 1000: D(r[4]) for r in rijen})
        if len(rijen) < 1000:
            return dict(sorted(koers.items())[:-1])      # de laatste dag loopt nog
        vanaf = rijen[-1][0] + 1


def speel(koersen, begin, inleg=D(10), noodstop=True):
    # Alleen dagen waarop beide munten een koers hebben.
    dagen = [d for d in koersen["B"] if d in koersen["E"]]
    potje, trend, top, daling, aantal, gestopt = Potje(inleg, inleg), None, inleg, D(0), 0, None
    for i, dag in enumerate(dagen):
        if i < DAGEN or dag < begin:
            continue
        prijs = {m: koersen[m][dag] for m in MUNTEN}
        maandag = datetime.fromtimestamp(dag, timezone.utc).weekday() == 0
        if maandag:
            trend = {m: boven_trend([koersen[m][d] for d in dagen[i - DAGEN:i]]) for m in MUNTEN}
        if trend is None:
            continue
        orders, stop = besluit(potje, trend, prijs, REGELS, kopen_mag=maandag)
        if stop and not noodstop:
            orders, stop = [], False
        for m, kant, n in orders:
            bedrag = n * prijs[m] * (1 + VERSCHIL if kant == "buy" else 1 - VERSCHIL)
            kosten = bedrag * KOSTEN
            potje.eur += -bedrag - kosten if kant == "buy" else bedrag - kosten
            potje.munt[m] += n if kant == "buy" else -n
            potje.kosten += kosten
            aantal += 1
        waarde = potje.waarde(prijs)
        top = max(top, waarde)
        daling = min(daling, waarde / top - 1)
        if stop:
            gestopt = datetime.fromtimestamp(dag, timezone.utc).date()
            break
    jaren = (dagen[-1] - max(begin, dagen[DAGEN])) / DAG / 365
    return {"eind": round(float(waarde), 2), "per_jaar_%": round((float(waarde / inleg) ** (1 / jaren) - 1) * 100, 1),
            "diepste_daling_%": round(float(daling) * 100), "orders": aantal, "kosten": round(float(potje.kosten), 2),
            "noodstop": str(gestopt) if gestopt else "nee"}


if __name__ == "__main__":
    koersen = {"B": haal("BTCEUR"), "E": haal("ETHEUR")}
    for jaar in ("2020-07-20", "2021-01-04", "2021-11-08", "2022-01-03", "2023-01-02", "2024-01-01", "2025-01-06", "2025-12-29"):
        begin = int(datetime.fromisoformat(jaar + "T00:00+00:00").timestamp())
        print(jaar, speel(koersen, begin))
