import json
import os
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from unittest.mock import Mock, patch

from brede_bot import bot, doorlopen
from brede_bot.strategie import Kaars, breekt_uit, bruikbaar, btc_stijgt, helft_verkopen
from trend_v2 import kraken

UUR = 3600
NU = int(datetime(2027, 1, 4, 8, 7, tzinfo=timezone.utc).timestamp())       # 7 minuten na een kaars
MUNTEN = {  # paar: (sleutel, wsname, bezit, minimum, omzet per kaars)
    "XBTEUR": ("XXBTZEUR", "XBT/EUR", "XXBT", "0.00006", 9000),
    "XDGEUR": ("XDGEUR", "XDG/EUR", "XXDG", "50", 500),
    "PEPEEUR": ("PEPEEUR", "PEPE/EUR", "PEPE", "20", 900),
    "USDCEUR": ("USDCEUR", "USDC/EUR", "USDC", "5", 8000),
    "DUUREUR": ("DUUREUR", "DUUR/EUR", "DUUR", "200", 7000),      # minimale order van €20
}


class NepKraken:
    """Voert orders uit volgens de regels van Kraken en houdt account, tijd en stops bij."""

    def __init__(self, eur="10", btc=True, breekt=("XDGEUR", "PEPEEUR", "USDCEUR", "DUUREUR")):
        self.saldo = {"ZEUR": D(eur)}
        self.orders, self.geplaatst, self.gekeurd = {}, [], []
        self.btc, self.breekt, self.nu = btc, breekt, NU
        self.koers = {p: D("0.1") for p in MUNTEN}
        self.spread, self.aanbod, self.vulling = D(1), "1000000", D(1)
        self.weiger, self.time_out = {}, None
        self.top24 = D("0.1")

    def openbaar(self, methode, **p):
        if methode == "AssetPairs":
            return {k: {"altname": a, "wsname": w, "quote": "ZEUR", "status": "online", "ordermin": m,
                        "lot_decimals": 5, "tick_size": "0.00001", "base": b}
                    for a, (k, w, b, m, _) in MUNTEN.items()}
        if methode == "Ticker":
            return {MUNTEN[a][0]: {"b": [str(self.koers[a])], "a": [str(self.koers[a] * self.spread)],
                                   "h": ["0", str(self.top24)]}
                    for a in ([p["pair"]] if "pair" in p else MUNTEN)}
        sleutel, *_, omzet = MUNTEN[p["pair"]]
        if methode == "Depth":
            return {sleutel: {"asks": [[str(self.koers[p["pair"]] * self.spread), self.aanbod, 0]], "bids": []}}
        assert methode == "OHLC" and p["interval"] == (240 if p["pair"] == "XBTEUR" else 30)
        lengte = p["interval"] * 60
        lopend = self.nu // lengte * lengte
        rijen = [[lopend - i * lengte, "0.09", "0.095", "0.08", "0.09", "1", str(omzet), 1] for i in range(719, -1, -1)]
        hoog = self.btc if p["pair"] == "XBTEUR" else p["pair"] in self.breekt
        rijen[-2][4] = "0.1" if hoog else "0.085"
        rijen[-1][4] = "0.001" if hoog else "9"                   # lopende kaars mag niet meetellen
        if p["pair"] == "XBTEUR":
            rijen[-1][4] = "0.1" if hoog else "0.08"              # maar bij Bitcoin juist wel
        return {sleutel: rijen, "last": 0}

    def lees(self, methode, **p):
        if methode == "Balance":
            return {k: str(v) for k, v in self.saldo.items()}
        kies = {t: o for t, o in self.orders.items() if o["open"] == (methode == "OpenOrders")}
        return {"open": kies} if methode == "OpenOrders" else {"closed": kies, "cursor": {}}

    def _vul(self, order, aantal):
        paar, koop = order["descr"]["pair"], order["descr"]["type"] == "buy"
        bedrag = aantal * self.koers[paar] * (self.spread if koop else 1)
        kosten, bezit = bedrag * D("0.008"), MUNTEN[paar][2]
        self.saldo["ZEUR"] += -bedrag - kosten if koop else bedrag - kosten
        self.saldo[bezit] = self.saldo.get(bezit, D(0)) + (aantal if koop else -aantal)
        assert min(self.saldo.values()) >= 0, "meer uitgegeven dan er is"
        order.update(vol_exec=str(aantal), cost=str(bedrag), fee=str(kosten), open=False)

    def plaats(self, **o):
        minimum, aantal = D(MUNTEN[o["pair"]][3]), D(o["volume"])
        assert aantal >= minimum and "leverage" not in o and len(o["cl_ord_id"]) <= 18
        assert o["cl_ord_id"] not in [x["cl_ord_id"] for x in self.orders.values()]
        if o.get("validate"):
            self.gekeurd.append(o)
            return {}
        fout = self.weiger.get((o["pair"], o["ordertype"]))
        if fout:
            raise kraken.KrakenFout(fout)
        self.geplaatst.append(o)
        order = {"cl_ord_id": o["cl_ord_id"], "descr": {"pair": o["pair"], "type": o["type"]}, "vol": o["volume"],
                 "vol_exec": "0", "cost": "0", "fee": "0", "opentm": len(self.orders), "open": True}
        vast = sum(D(x["vol"]) for x in self.orders.values() if x["open"])
        if o["type"] == "sell":
            assert self.saldo[MUNTEN[o["pair"]][2]] - vast >= aantal, "munten zitten nog vast in een stop"
        self.orders[f"T{len(self.orders)}"] = order
        if o["ordertype"] == "limit":
            assert o["timeinforce"] == "IOC"
            self._vul(order, aantal * self.vulling)
        else:
            assert (o["ordertype"], o["price"], o["type"]) == ("trailing-stop", "+25%", "sell")
        if self.time_out == o["ordertype"]:
            self.time_out = None
            raise TimeoutError
        return {}

    def annuleer(self, ident):
        for o in self.orders.values():
            if o["cl_ord_id"] == ident and o["open"]:
                o["open"] = False
                return {}
        raise kraken.KrakenFout("EOrder:Unknown order")

    def raak_stop(self):
        for o in self.orders.values():
            if o["open"]:
                self._vul(o, D(o["vol"]))

    def stops(self):
        return [D(o["vol"]) for o in self.orders.values() if o["open"]]


class BotTest(unittest.TestCase):
    def draai(self, nep, uren=0.0, stand="live", oude_bot=False, inleg="10", schakelaar="ja"):
        nep.nu = int(NU + uren * UUR)
        tik = iter(range(1000))
        config = Mock(read_text=lambda: json.dumps({"live": {"trading_enabled": oude_bot}}))
        with patch.multiple(kraken, openbaar=nep.openbaar, lees=nep.lees, plaats=nep.plaats, annuleer=nep.annuleer), \
                patch.object(bot, "OUDE_BOT", config), patch("brede_bot.bot.time.sleep"), \
                patch.object(bot, "nieuw_id", lambda s: f"brd-{nep.nu + next(tik):012d}{s}"), \
                patch.dict(os.environ, {"BREDE_BOT_LIVE": schakelaar}), patch("builtins.print"):
            bot.ronde(D(inleg), stand, nep.nu)

    def soorten(self, nep):
        return [(o["pair"], o["type"], o["ordertype"]) for o in nep.geplaatst]

    def test_koopt_meest_verhandelde_uitbraak_en_zet_stop(self):
        nep = NepKraken(eur="500")
        self.draai(nep)
        self.assertEqual(self.soorten(nep), [("PEPEEUR", "buy", "limit"), ("PEPEEUR", "sell", "trailing-stop")])
        self.assertEqual(nep.stops(), [nep.saldo["PEPE"]])
        self.assertGreaterEqual(nep.saldo["ZEUR"], 490)
        self.assertLess(nep.saldo["ZEUR"], D("490.2"))

    def test_herhaalde_run_doet_niets(self):
        nep = NepKraken()
        for uren in (0, 0.5, 1, 4, 8):
            self.draai(nep, uren)
        self.assertEqual(len(nep.geplaatst), 2)

    def test_bitcoin_filter_geldt_alleen_als_het_aan_staat(self):
        for kaarsen, aantal in ((0, 2), (120, 0)):
            nep = NepKraken(btc=False)
            with patch.object(bot, "BTC_KAARSEN", kaarsen):
                self.draai(nep)
            self.assertEqual(len(nep.geplaatst), aantal)

    def test_koopt_niet_zonder_uitbraak_of_ver_onder_de_top(self):
        ver = NepKraken()
        ver.top24 = D("0.11")
        for nep in (NepKraken(breekt=()), ver):
            self.draai(nep)
            self.assertEqual(nep.geplaatst, [])

    def test_koopt_niet_bij_grote_spread_of_te_weinig_aanbod(self):
        for veld, waarde in (("spread", D("1.02")), ("aanbod", "3")):
            nep = NepKraken()
            setattr(nep, veld, waarde)
            self.draai(nep)
            self.assertEqual(nep.geplaatst, [])

    def test_koopt_niet_als_koers_al_is_weggelopen(self):
        nep = NepKraken()
        nep.koers["PEPEEUR"] = D("0.11")
        self.draai(nep)
        self.assertEqual(nep.geplaatst[0]["pair"], "XDGEUR")

    def test_slaat_munt_over_die_je_zelf_hebt_of_die_kraken_weigert(self):
        zelf, geweigerd = NepKraken(), NepKraken()
        zelf.saldo["PEPE"] = D(1000)
        geweigerd.weiger = {("PEPEEUR", "limit"): "EAccount:Invalid permissions"}
        for nep in (zelf, geweigerd):
            self.draai(nep)
            self.assertEqual(nep.geplaatst[0]["pair"], "XDGEUR")

    def test_stelt_winst_veilig_en_beschermt_de_rest(self):
        nep = NepKraken()
        self.draai(nep)
        begin = nep.saldo["PEPE"]
        nep.koers["PEPEEUR"] = D("0.126")
        self.draai(nep, 5)
        self.draai(nep, 6)
        self.assertEqual(len(nep.geplaatst), 4)
        self.assertAlmostEqual(nep.saldo["PEPE"], begin / 2, 4)
        self.assertEqual(nep.stops(), [nep.saldo["PEPE"]])
        # Raakt de rest daarna de stop, dan is het potje nog steeds niet kleiner dan bij de start.
        nep.koers["PEPEEUR"] *= D("0.75")
        nep.raak_stop()
        self.assertGreater(nep.saldo["ZEUR"], 10)

    def test_nieuwe_positie_krijgt_weer_een_winstmoment(self):
        nep = NepKraken()
        self.draai(nep)
        nep.koers["PEPEEUR"] = D("0.126")
        self.draai(nep, 1)
        nep.raak_stop()
        nep.koers["PEPEEUR"] = D("0.1")
        self.draai(nep, 4)
        nep.koers["PEPEEUR"] = D("0.126")
        self.draai(nep, 5)
        self.assertEqual([o["type"] for o in nep.geplaatst if o["ordertype"] == "limit"], ["buy", "sell"] * 2)

    def test_geraakte_stop_geeft_nieuwe_kans(self):
        nep = NepKraken()
        self.draai(nep)
        nep.koers["PEPEEUR"] = D("0.075")
        nep.raak_stop()
        nep.koers["PEPEEUR"] = D("0.1")
        self.draai(nep, 0.2)                                     # zelfde kaars: niet opnieuw kopen
        self.assertEqual(len(nep.geplaatst), 2)
        self.draai(nep, 4)
        self.assertEqual(nep.geplaatst[2]["type"], "buy")
        self.assertLess(D(nep.geplaatst[2]["volume"]), D(nep.geplaatst[0]["volume"]))

    def test_noodstop_verkoopt_en_koopt_nooit_meer(self):
        nep = NepKraken()
        self.draai(nep)
        nep.koers["PEPEEUR"] = D("0.045")
        nep.vulling = D("0.5")
        self.draai(nep, 1)
        nep.koers["PEPEEUR"], nep.vulling = D("0.3"), D(1)
        self.draai(nep, 1.5)
        self.assertEqual((nep.saldo["PEPE"], nep.stops()), (0, []))
        aantal = len(nep.geplaatst)
        nep.koers["PEPEEUR"] = D("0.1")
        self.draai(nep, 4)
        self.assertEqual(len(nep.geplaatst), aantal)

    def test_time_out_bij_kopen_wordt_hersteld_met_stop(self):
        nep = NepKraken()
        nep.time_out = "limit"
        with self.assertRaises(TimeoutError):
            self.draai(nep)
        self.draai(nep, 0.5)
        self.assertEqual([o["type"] for o in nep.geplaatst], ["buy", "sell"])
        self.assertEqual(nep.stops(), [nep.saldo["PEPE"]])

    def test_time_out_bij_stop_geeft_geen_dubbele_stop(self):
        nep = NepKraken()
        nep.time_out = "trailing-stop"
        with self.assertRaises(TimeoutError):
            self.draai(nep)
        self.draai(nep, 0.5)
        self.assertEqual(len(nep.geplaatst), 2)

    def test_geweigerde_stop_verkoopt_en_blokkeert_kopen(self):
        nep = NepKraken()
        nep.weiger = {("PEPEEUR", "trailing-stop"): "EGeneral:Invalid arguments"}
        with self.assertRaises(bot.Stop):
            self.draai(nep)
        self.assertEqual(nep.saldo["PEPE"], 0)
        self.draai(nep, 4)
        self.assertEqual([o["type"] for o in nep.geplaatst], ["buy", "sell"])

    def test_tijdelijke_fout_bij_stop_verkoopt_niet(self):
        nep = NepKraken()
        nep.weiger = {("PEPEEUR", "trailing-stop"): "EService:Unavailable"}
        with self.assertRaises(kraken.KrakenFout):
            self.draai(nep)
        nep.weiger = {}
        self.draai(nep, 0.5)
        self.assertEqual(nep.stops(), [nep.saldo["PEPE"]])

    def test_verkoopt_alleen_eigen_munten(self):
        nep = NepKraken()
        self.draai(nep)
        eigen = nep.saldo["PEPE"]
        nep.saldo["PEPE"] += 1000
        nep.koers["PEPEEUR"] = D("0.126")
        self.draai(nep, 1)
        nep.raak_stop()
        self.assertEqual(nep.saldo["PEPE"], 1000)
        self.assertGreater(eigen, 0)

    def test_munten_in_earn_tellen_mee_en_verdwenen_munten_stoppen_de_bot(self):
        nep = NepKraken()
        self.draai(nep)
        nep.saldo["PEPE.F"] = nep.saldo.pop("PEPE")
        self.draai(nep, 1)
        nep.saldo["PEPE.F"] -= 1
        with self.assertRaises(bot.Stop):
            self.draai(nep, 1.5)

    def test_koopt_niet_met_oude_bot_of_te_weinig_geld(self):
        nep, arm = NepKraken(), NepKraken(eur="9")
        self.draai(nep, oude_bot=True)
        self.draai(arm)
        self.assertEqual(nep.geplaatst + arm.geplaatst, [])

    def test_weigert_live_zonder_schakelaar_en_te_grote_inleg(self):
        nep = NepKraken()
        with self.assertRaises(bot.Stop):
            self.draai(nep, schakelaar="")
        with self.assertRaises(bot.Stop):
            self.draai(nep, inleg="21")
        self.assertEqual(nep.geplaatst, [])

    def test_controleren_en_bekijken_plaatsen_niets(self):
        nep = NepKraken()
        self.draai(nep, stand="controleren", schakelaar="")
        self.assertEqual((len(nep.gekeurd), len(nep.geplaatst)), (2, 0))
        nep.lees = nep.plaats = Mock(side_effect=AssertionError)
        self.draai(nep, stand="bekijken", schakelaar="")


class RegelsTest(unittest.TestCase):
    def rij(self, *slot):
        basis = [Kaars(i, 1.0, 0.9 + i % 2 / 100, 1) for i in range(700)]
        return basis + [Kaars(700 + i, s, s, 1) for i, s in enumerate(slot)]

    def test_uitbraak(self):
        self.assertTrue(breekt_uit(self.rij(1.01)))
        self.assertFalse(breekt_uit(self.rij(1.0)))
        self.assertFalse(breekt_uit(self.rij(1.2, 1.1)))
        self.assertFalse(breekt_uit(self.rij(1.01)[-100:]))       # te nieuwe munt

    def test_btc(self):
        self.assertTrue(btc_stijgt([Kaars(0, 1, 1, 1)] * 119 + [Kaars(0, 2, 2, 1)], 120))
        with self.assertRaises(ValueError):
            btc_stijgt([Kaars(0, 1, 1, 1)] * 119, 120)

    def test_bruikbaar(self):
        self.assertEqual([m for m in ("XDG", "PEPE", "USDC", "EURC", "XBT", "PAXG", "USELESS") if bruikbaar(m)],
                         ["XDG", "PEPE", "USELESS"])

    def test_helft_alleen_als_beide_delen_verkoopbaar_blijven(self):
        self.assertEqual(helft_verkopen(D(10), D(1), D("1.25"), False, D(5), D(1)), 5)
        self.assertEqual(helft_verkopen(D(9), D(1), D("1.25"), False, D(5), D(1)), 0)
        self.assertEqual(helft_verkopen(D(10), D(1), D("1.24"), False, D(5), D(1)), 0)
        self.assertEqual(helft_verkopen(D(10), D(1), D(2), True, D(5), D(1)), 0)

    def test_order_ids(self):
        ident = bot.koop_id(NU, {})
        self.assertEqual((ident, bot.soort(ident), bot.soort(bot.nieuw_id("w"))), ("brd-2701040800b0", "b", "w"))
        self.assertIsNone(bot.koop_id(NU, {ident: {"vol_exec": "1"}}))
        self.assertEqual(bot.koop_id(NU, {ident: {"vol_exec": "0"}}), "brd-2701040800b1")


class DoorlopenTest(unittest.TestCase):
    def test_elk_half_uur_ook_na_een_mislukte_ronde(self):
        klok, rondes = [float(NU)], []

        def ronde(opdracht):
            rondes.append(klok[0])
            klok[0] += 400                                       # een zoekronde duurt ruim 6 minuten
            return Mock(returncode=len(rondes) == 2)

        with patch("brede_bot.doorlopen.time.time", lambda: klok[0]), patch("builtins.print"), \
                patch("brede_bot.doorlopen.time.sleep", lambda s: klok.__setitem__(0, klok[0] + s)), \
                patch("brede_bot.doorlopen.subprocess.run", ronde):
            self.assertEqual(doorlopen.loop([]), 1)
        self.assertEqual([t - NU for t in rondes], [0, 23 * 60 + 15, 53 * 60 + 15, 83 * 60 + 15])


if __name__ == "__main__":
    unittest.main()
