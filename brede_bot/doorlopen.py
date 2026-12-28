"""Draait elk half uur een liveronde, twee uur lang. Daarna start de workflow zelf de volgende run.

GitHub start geplande taken in deze repository vaak uren te laat. Te laat voor een bot die binnen 100 minuten
moet kopen en op +25% winst let.
"""
import subprocess
import sys
import time

DUUR = 110 * 60
HALF_UUR = 30 * 60
MARGE = 15                 # seconden na het hele en halve uur, zodat de kaars van Kraken zeker gesloten is


def volgende(nu):
    return ((nu - MARGE) // HALF_UUR + 1) * HALF_UUR + MARGE


def loop(argumenten):
    """Geeft het aantal mislukte rondes. Een mislukte ronde houdt de volgende niet tegen."""
    einde, mislukt = time.time() + DUUR, 0
    while True:
        print(f"--- {time.strftime('%d-%m %H:%M', time.gmtime())} UTC", flush=True)
        mislukt += subprocess.run([sys.executable, "-m", "brede_bot.bot", "--live", *argumenten]).returncode != 0
        straks = volgende(time.time())
        if straks > einde:
            return mislukt
        time.sleep(straks - time.time())


if __name__ == "__main__":
    fouten = loop(sys.argv[1:])
    sys.exit(f"{fouten} rondes mislukt" if fouten else 0)
