"""Kleine Kraken-koppeling zonder externe pakketten."""
import base64
import hashlib
import hmac
import json
import os
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASIS = "https://api.kraken.com"


class KrakenFout(RuntimeError):
    """Kraken gaf een antwoord met een fout: de aanvraag is geweigerd."""


class _GeenOmleiding(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _aanvraag(pad, data=None, kop=None):
    with build_opener(_GeenOmleiding()).open(Request(BASIS + pad, data, kop or {}), timeout=15) as r:
        antwoord = json.load(r)
    if antwoord.get("error"):
        raise KrakenFout(", ".join(antwoord["error"]))
    return antwoord["result"]


def _met_herhaling(doe, pogingen=4):
    """Alleen voor aanvragen die niets veranderen."""
    for i in range(pogingen):
        try:
            return doe()
        except (KrakenFout, URLError, TimeoutError) as fout:
            tijdelijk = not isinstance(fout, KrakenFout) or any(
                s in str(fout) for s in ("Rate limit", "Invalid nonce", "Unavailable", "Busy"))
            if not tijdelijk or i == pogingen - 1:
                raise
            time.sleep(3 * (i + 1))


def openbaar(methode, **params):
    return _met_herhaling(lambda: _aanvraag(f"/0/public/{methode}?{urlencode(params)}"))


def _prive(methode, params):
    pad = f"/0/private/{methode}"
    # Milliseconden, net als de oude bot. Een grotere eenheid op dezelfde sleutel zou de
    # aanvragen van de oude bot blijvend ongeldig maken.
    nonce = time.time_ns() // 1_000_000
    inhoud = json.dumps({"nonce": nonce, **params}).encode()
    som = hashlib.sha256(str(nonce).encode() + inhoud).digest()
    geheim = base64.b64decode(os.environ["KRAKEN_API_SECRET"])
    teken = hmac.new(geheim, pad.encode() + som, hashlib.sha512).digest()
    return _aanvraag(pad, inhoud, {"Content-Type": "application/json", "API-Key": os.environ["KRAKEN_API_KEY"],
                                   "API-Sign": base64.b64encode(teken).decode()})


def lees(methode, **params):
    time.sleep(1)
    return _met_herhaling(lambda: _prive(methode, params))


def plaats(**order):
    """Eén poging. Bij een time-out is onbekend of de order staat, dus nooit herhalen."""
    time.sleep(1)
    return _prive("AddOrder", order)


def annuleer(cl_ord_id):
    """Trek een order in. Eén poging; kijk daarna altijd of de order echt weg is."""
    time.sleep(1)
    return _prive("CancelOrder", {"cl_ord_id": cl_ord_id})
