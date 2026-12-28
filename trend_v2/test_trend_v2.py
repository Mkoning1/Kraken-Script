import json
import os
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from trend_v2 import bot, kraken
from trend_v2.strategie import KOSTEN, MARGE, Potje, besluit, boven_trend

DAG = 86400
MAANDAG = int(datetime(2027, 1, 4, 7, tzinfo=timezone.utc).timestamp())
REGELS = {"B": {"min": D("0.00006"), "stap": D("0.00000001"), "tik": D("0.1"), "bezit": "XXBT"},
          "E": {"min": D("0.002"), "stap": D("0.00000001"), "tik": D("0.01"), "bezit": "XETH"}}
PRIJS = {"B": D(45000), "E": D(1400)}
JA, NEE = {"B": True, "E": True}, {"B": False, "E": False}


class NepKraken:
    """Voert orders uit volgens de regels van Kraken en houdt het account bij."""

    def __init__(self, eur="10", stijgt=True, vulling="1"):
        self.saldo = {"ZEUR": D(eur)}
        self.dicht, self.open, self.geplaatst, self.gekeurd = {}, {}, [], []
        self.stijgt, self.vulling, self.koers = stijgt, D(vulling), dict(PRIJS)
        self.time_out = False

    def openbaar(self, methode, **p):
        info = {"B": ("XXBTZEUR", "XBTEUR", 1), "E": ("XETHZEUR", "ETHEUR", 2)}
        if methode == "AssetPairs":
            return {k: {"altname": a, "status": "online", "ordermin": str(REGELS[m]["min"]), "lot_decimals": 8,
                        "tick_size": str(REGELS[m]["tik"]), "base": REGELS[m]["bezit"]} for m, (k, a, _) in info.items()}
        m = "B" if p["pair"] == "XBTEUR" else "E"
        sleutel, prijs = info[m][0], self.koers[m]
        if methode == "Ticker":
            return {sleutel: {"b": [str(prijs)], "a": [str(prijs)]}}
        eind = MAANDAG // DAG * DAG
        rijen = [[eind - i * DAG, 0, 0, 0, "100", 0, 0, 0] for i in range(150, -1, -1)]
        rijen[-2][4] = "110" if self.stijgt else "90"     # zondag, de laatste volledige dag
        rijen[-1][4] = "1" if self.stijgt else "999"      # maandag loopt nog en mag niet meetellen
        return {sleutel: rijen, "last": 0}

    def lees(self, methode, **p):
        if methode == "Balance":
            return {k: str(v) for k, v in self.saldo.items()}
        if methode == "OpenOrders":
            return {"open": self.open}
        # Twee pagina's, zodat ook het doorbladeren wordt getest.
        items = list(self.dicht.items())
        half = len(items) // 2
        if p.get("cursor"):
            return {"closed": dict(items[half:]), "cursor": {}}
        return {"closed": dict(items[:half]), "cursor": {"next": "x"}}

    def plaats(self, **o):
        naam = {"XBTEUR": "B", "ETHEUR": "E"}[o["pair"]]
        r, n, prijs = REGELS[naam], D(o["volume"]), D(o["price"])
        assert o["ordertype"] == "limit" and o["timeinforce"] == "IOC" and "group_type" not in o
        assert n >= r["min"] and n % r["stap"] == 0 and prijs % r["tik"] == 0
        assert len(o["cl_ord_id"]) <= 18 and "leverage" not in o
        if o.get("validate"):
            self.gekeurd.append(o)
            return {"descr": {}}
        self.geplaatst.append(o)
        n = n * self.vulling // r["stap"] * r["stap"]
        koers = self.koers[naam]
        bedrag = n * koers
        kosten = bedrag * KOSTEN
        koop = o["type"] == "buy"
        self.saldo["ZEUR"] += -bedrag - kosten if koop else bedrag - kosten
        self.saldo[r["bezit"]] = self.saldo.get(r["bezit"], D(0)) + (n if koop else -n)
        assert min(self.saldo.values()) >= 0, "meer uitgegeven dan er is"
        self.dicht[f"TX{len(self.dicht)}"] = {
            "cl_ord_id": o["cl_ord_id"], "descr": {"pair": o["pair"], "type": o["type"]},
            "vol_exec": str(n), "cost": str(bedrag), "fee": str(kosten)}
        if self.time_out:
            raise TimeoutError
        return {"txid": ["TX"]}


class BotTest(unittest.TestCase):
    def draai(self, nep, nu=MAANDAG, stand="live", oude_bot=False, inleg="10", schakelaar="ja"):
        config = unittest.mock.Mock(read_text=lambda: json.dumps({"live": {"trading_enabled": oude_bot}}))
        with patch.multiple(kraken, openbaar=nep.openbaar, lees=nep.lees, plaats=nep.plaats), \
                patch.object(bot, "OUDE_BOT", config), patch("trend_v2.bot.time.sleep"), \
                patch.dict(os.environ, {"TREND_V2_LIVE": schakelaar}), patch("builtins.print"):
            bot.ronde(D(inleg), stand, nu)

    def test_koopt_beide_munten_binnen_inleg(self):
        nep = NepKraken(eur="500")
        self.draai(nep)
        self.assertEqual([o["type"] for o in nep.geplaatst], ["buy", "buy"])
        self.assertGreaterEqual(nep.saldo["ZEUR"], 490)
        self.assertLess(nep.saldo["ZEUR"], D("490.2"))

    def test_herhaalde_run_koopt_niet_dubbel(self):
        nep = NepKraken()
        for uur in range(4):
            self.draai(nep, MAANDAG + uur * 3600)
        self.draai(nep, MAANDAG + 3 * DAG)
        self.assertEqual(len(nep.geplaatst), 2)

    def test_gedeeltelijk_gevuld_koopt_niet_bij(self):
        nep = NepKraken(vulling="0.1")
        self.draai(nep)
        self.draai(nep, MAANDAG + DAG)
        self.assertEqual(len(nep.geplaatst), 2)

    def test_niet_gevuld_stopt_na_drie_pogingen(self):
        nep = NepKraken(vulling="0")
        for dag in range(5):
            self.draai(nep, MAANDAG + dag * DAG)
        self.assertEqual(len(nep.geplaatst), 6)

    def test_dalende_trend_verkoopt_alleen_eigen_munten(self):
        nep = NepKraken()
        self.draai(nep)
        eigen = nep.saldo["XXBT"]
        nep.saldo["XXBT"] += D("0.5")
        nep.stijgt = False
        self.draai(nep, MAANDAG + 7200)
        self.assertEqual(nep.saldo["XXBT"], D("0.5"))
        self.assertEqual(nep.saldo["XETH"], 0)
        self.assertGreater(eigen, 0)

    def test_dalende_trend_koopt_niets(self):
        nep = NepKraken(stijgt=False)
        self.draai(nep)
        self.assertEqual(nep.geplaatst, [])

    def test_noodstop_verkoopt_en_koopt_niet_terug(self):
        nep = NepKraken()
        self.draai(nep)
        nep.koers = {m: p * D("0.55") for m, p in PRIJS.items()}
        self.draai(nep, MAANDAG + DAG)
        self.assertEqual([o["type"] for o in nep.geplaatst], ["buy", "buy", "sell", "sell"])
        nep.koers = dict(PRIJS)
        with patch.object(bot, "peildag", return_value=bot.peildag(MAANDAG)):
            self.draai(nep, MAANDAG + 7 * DAG)
        self.assertEqual(len(nep.geplaatst), 4)

    def test_noodstop_blijft_ook_na_halve_verkoop_en_herstel(self):
        nep = NepKraken()
        self.draai(nep)
        nep.koers = {m: p * D("0.55") for m, p in PRIJS.items()}
        nep.vulling = D("0.3")
        self.draai(nep, MAANDAG + DAG)
        nep.koers, nep.vulling = {m: p * 3 for m, p in PRIJS.items()}, D(1)
        self.draai(nep, MAANDAG + 2 * DAG)
        self.assertEqual([o["type"] for o in nep.geplaatst[2:]], ["sell"] * 4)
        self.assertEqual((nep.saldo["XXBT"], nep.saldo["XETH"]), (0, 0))

    def test_koopt_niet_als_oude_bot_aan_staat(self):
        nep = NepKraken()
        self.draai(nep, oude_bot=True)
        self.assertEqual(nep.geplaatst, [])

    def test_koopt_niet_bij_onbekende_munten_of_te_weinig_geld(self):
        nep = NepKraken()
        nep.saldo["XXBT"] = D(1)
        self.draai(nep)
        arm = NepKraken(eur="9")
        self.draai(arm)
        self.assertEqual(nep.geplaatst + arm.geplaatst, [])

    def test_time_out_wordt_niet_herhaald_en_daarna_herkend(self):
        nep = NepKraken()
        nep.time_out = True
        with self.assertRaises(TimeoutError):
            self.draai(nep)
        self.assertEqual(len(nep.geplaatst), 1)
        nep.time_out = False
        self.draai(nep, MAANDAG + DAG)
        self.assertEqual([o["pair"] for o in nep.geplaatst], ["XBTEUR", "ETHEUR"])

    def test_weigert_live_zonder_schakelaar_en_te_grote_inleg(self):
        nep = NepKraken()
        with self.assertRaises(bot.Stop):
            self.draai(nep, schakelaar="")
        with self.assertRaises(bot.Stop):
            self.draai(nep, inleg="21")
        self.assertEqual(nep.geplaatst, [])

    def test_open_eigen_order_stopt_de_bot(self):
        nep = NepKraken()
        nep.open = {"TX": {"cl_ord_id": "tv2-260101-Bb0"}}
        with self.assertRaises(bot.Stop):
            self.draai(nep)

    def test_controleren_laat_alleen_keuren(self):
        nep = NepKraken()
        self.draai(nep, stand="controleren", schakelaar="")
        self.assertEqual((len(nep.gekeurd), len(nep.geplaatst)), (2, 0))

    def test_bekijken_gebruikt_geen_sleutels(self):
        nep = NepKraken()
        nep.lees = nep.plaats = unittest.mock.Mock(side_effect=AssertionError)
        self.draai(nep, stand="bekijken", schakelaar="")


class RegelsTest(unittest.TestCase):
    def test_peildag_is_laatste_volledige_zondag(self):
        for dag in range(7):
            peil = datetime.fromtimestamp(bot.peildag(MAANDAG + dag * DAG), timezone.utc)
            self.assertEqual(f"{peil:%Y-%m-%d}", "2027-01-03")

    def test_gat_in_koersen_is_een_fout(self):
        rijen = [[i * DAG, 0, 0, 0, "1"] for i in range(120)]
        self.assertEqual(len(bot.slotkoersen(rijen, 119 * DAG)), 100)
        with self.assertRaises(bot.Stop):
            bot.slotkoersen(rijen[:60] + rijen[61:], 119 * DAG)
        with self.assertRaises(bot.Stop):
            bot.slotkoersen(rijen, 120 * DAG)

    def test_aankoop_past_ook_op_de_slechtste_prijs(self):
        for inleg in range(10, 21):
            orders, _ = besluit(Potje(D(inleg), D(inleg)), JA, PRIJS, REGELS)
            self.assertLessEqual(sum(n * PRIJS[m] * (1 + MARGE) * (1 + KOSTEN) for m, _, n in orders), inleg)
            self.assertEqual(len(orders), 2)

    def test_trend(self):
        self.assertTrue(boven_trend([D(1)] * 99 + [D(2)]))
        self.assertFalse(boven_trend([D(1)] * 100))
        with self.assertRaises(ValueError):
            boven_trend([D(1)] * 99)

    def test_handtekening_gebruikt_milliseconden(self):
        with patch.object(kraken, "_aanvraag") as aanvraag, \
                patch.dict(os.environ, {"KRAKEN_API_KEY": "k", "KRAKEN_API_SECRET": "c2VjcmV0"}):
            kraken._prive("Balance", {})
        self.assertEqual(len(str(json.loads(aanvraag.call_args.args[1])["nonce"])), 13)


if __name__ == "__main__":
    unittest.main()
