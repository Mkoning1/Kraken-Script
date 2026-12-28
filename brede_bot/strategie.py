"""De handelsregels van de brede bot. Alleen rekenwerk: geen netwerk, geen klok, geen sleutels."""
from dataclasses import dataclass
from decimal import Decimal as D

UITBRAAK = 55              # kaarsen van 4 uur, ruim 9 dagen
BTC_KAARSEN = 0            # Bitcoin-filter in kaarsen van 4 uur, 0 = uit, 120 = 20 dagen
OMZET_KAARSEN = 180        # 30 dagen
RSI = 14
STOP = 25                  # procent onder de hoogste koers
WINST = D("1.25")          # vanaf deze koers ten opzichte van de aankoop gaat de helft eruit
NOODSTOP = D("0.5")        # deel van de inleg waaronder de bot blijvend stopt
KOSTEN = D("0.008")        # taker-tarief van Kraken

# Volgen een andere koers of worden al door trend-V2 gehandeld.
OVERSLAAN = {
    "XBT", "ETH", "DAI", "UST", "GBP", "AUD", "CHF", "CAD", "JPY", "PAXG", "XAUT", "TBTC", "WBTC",
    "LSETH", "MSOL", "JITOSOL", "STETH", "WSTETH", "AEUR",
}


@dataclass
class Kaars:
    begin: int
    hoog: float
    slot: float
    omzet: float           # in euro


def bruikbaar(naam):
    """`naam` is de munt uit wsname, bijvoorbeeld XDG uit XDG/EUR."""
    return naam not in OVERSLAAN and "USD" not in naam and not naam.startswith("EUR")


def rsi(slot):
    """RSI met exponentieel gewogen gemiddelden, zoals in de backtest."""
    op = neer = 0.0
    for vorige, nu in zip(slot, slot[1:]):
        op = op * (1 - 1 / RSI) + max(nu - vorige, 0)
        neer = neer * (1 - 1 / RSI) + max(vorige - nu, 0)
    return 100 * op / (op + neer) if op + neer else 50


def btc_stijgt(kaarsen, lengte):
    slot = [k.slot for k in kaarsen[-lengte:]]
    if len(slot) < lengte:
        raise ValueError(f"Minstens {lengte} kaarsen van Bitcoin nodig, kreeg er {len(slot)}")
    return slot[-1] > sum(slot) / lengte


def breekt_uit(kaarsen):
    """Sluit de laatste kaars boven de hoogste koers van de 55 kaarsen ervoor?"""
    if len(kaarsen) < OMZET_KAARSEN:
        return False                       # te nieuw om te beoordelen
    laatste = kaarsen[-1]
    return laatste.slot > max(k.hoog for k in kaarsen[-UITBRAAK - 1:-1]) and rsi([k.slot for k in kaarsen]) > 50


def omzet(kaarsen):
    recent = kaarsen[-OMZET_KAARSEN:]
    return sum(k.omzet for k in recent) / len(recent)


def naar_beneden(waarde, stap):
    return waarde // stap * stap


def helft_verkopen(bezit, aankoop, bied, al_gedaan, minimum, stap):
    """Hoeveel er nu uit mag om winst veilig te stellen. Beide helften moeten verkoopbaar blijven."""
    helft = naar_beneden(bezit / 2, stap)
    if al_gedaan or bied < aankoop * WINST or helft < minimum or bezit - helft < minimum:
        return D(0)
    return helft
