"""De handelsregels van trend-V2. Alleen rekenwerk: geen netwerk, geen klok, geen sleutels.

De bot en de backtest gebruiken allebei `besluit`, zodat de test meet wat er echt gebeurt.
"""
from dataclasses import dataclass, field
from decimal import Decimal as D

MUNTEN = {"B": "XBTEUR", "E": "ETHEUR"}   # code in het order-id -> Kraken-paar
DAGEN = 100                                # lengte van het gemiddelde
NOODSTOP = D("0.6")                        # deel van de inleg waaronder alles wordt verkocht
KOSTEN = D("0.008")                        # taker-tarief van Kraken
MARGE = D("0.003")                         # hoeveel slechter dan de beste prijs een order mag worden


@dataclass
class Potje:
    """Het geld van deze bot: alleen wat via zijn eigen orders is gekocht en verkocht."""
    inleg: D
    eur: D
    munt: dict = field(default_factory=lambda: {m: D(0) for m in MUNTEN})
    kosten: D = D(0)

    def waarde(self, prijs):
        return self.eur + sum(self.munt[m] * prijs[m] for m in MUNTEN)


def naar_beneden(waarde, stap):
    return waarde // stap * stap


def boven_trend(slotkoersen):
    """Staat de laatste slotkoers boven het gemiddelde van de laatste 100 dagen?"""
    laatste = slotkoersen[-DAGEN:]
    if len(laatste) < DAGEN:
        raise ValueError(f"Minstens {DAGEN} slotkoersen nodig, kreeg er {len(laatste)}")
    return laatste[-1] > sum(laatste) / DAGEN


def besluit(potje, trend, prijs, regels, kopen_mag=True):
    """Geef (orders, noodstop). Een order is (munt, 'sell' of 'buy', hoeveelheid).

    Verkopen staan vooraan. Een aankoop gebruikt alleen euro's die nu al vrij zijn.
    """
    def verkoopbaar(m):
        return potje.munt[m] >= regels[m]["min"]

    waarde = potje.waarde(prijs)
    if waarde <= potje.inleg * NOODSTOP:
        return [(m, "sell", potje.munt[m]) for m in MUNTEN if verkoopbaar(m)], True

    orders = [(m, "sell", potje.munt[m]) for m in MUNTEN if not trend[m] and verkoopbaar(m)]
    if kopen_mag:
        vrij = potje.eur
        for m in MUNTEN:
            if not trend[m] or verkoopbaar(m):
                continue
            bedrag = min(waarde / len(MUNTEN), vrij)
            # Genoeg overhouden voor de kosten, ook als de order op de uiterste prijs wordt gevuld.
            aantal = naar_beneden(bedrag / (prijs[m] * (1 + MARGE) * (1 + KOSTEN)), regels[m]["stap"])
            if aantal >= regels[m]["min"]:
                orders.append((m, "buy", aantal))
                vrij -= bedrag
    return orders, False
