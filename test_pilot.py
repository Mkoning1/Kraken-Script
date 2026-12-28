import os
import unittest
from unittest.mock import patch, call
from decimal import Decimal as D
import pilot as p

PAIR = dict(altname="SOLEUR", status="online", tick_size=".01",
            lot_decimals=8, ordermin=".05", costmin=".45")


class Tests(unittest.TestCase):
    def test_budget(self):
        for eur in range(10,21):
            order = p.bracket(PAIR,D("99.9"),D(100),D(eur))
            buy = order["primary_order"]
            self.assertLessEqual(D(buy["volume"])*100*(1+p.FEE),eur)
            self.assertNotIn("leverage", buy)
            self.assertEqual([D(x["price"]) for x in order["orders"]],[110,95])
            self.assertTrue(all(x["type"]=="sell" for x in order["orders"]))

    def test_refusals(self):
        for bid,ask,eur in [(99,100,10),(200,200,10),(100,100,21),(100,100,9)]:
            self.assertIsNone(p.bracket(PAIR,D(bid),D(ask),D(eur)))
        self.assertIsNone(p.bracket(dict(PAIR,costmin="10"),D(100),D(100),D(10)))

    def test_closed_only(self):
        rows=[[900*i,0,"100",0,"99",0,"10"] for i in range(14)]
        rows[-1][4:]=["105",0,"30"]
        self.assertIsNone(p.breakout(rows,11700))
        rows[-2][4:]=["103",0,"21"]
        self.assertTrue(p.breakout(rows,11700))
        self.assertIsNone(p.breakout(rows,12600))

    @patch("pilot.private")
    @patch("pilot.scan",return_value={"group_type":"bracket"})
    def test_default(self,scan,api):
        p.session(D(10))
        api.assert_not_called()

    @patch.dict(os.environ,{"PILOT_ARM":""})
    @patch("pilot.private")
    def test_not_armed(self,api):
        with self.assertRaises(RuntimeError):
            p.session(D(10),True)
        api.assert_not_called()

    @patch("pilot.private")
    def test_cooldown(self,api):
        for responses in [[{"ZEUR":"9"}],[{"ZEUR":"10","XXBT":"1"}],
                          [{"ZEUR":"10"},{"open":{"order":1}}],
                          [{"ZEUR":"10"},{"open":{}},{"count":1}]]:
            api.side_effect=responses
            with self.assertRaises(RuntimeError):
                p.check_account(D(10))

    @patch.dict(os.environ,{"PILOT_ARM":"ONE-BRACKET","GITHUB_RUN_ATTEMPT":"1"})
    @patch("pilot.time.time",return_value=12345)
    @patch("pilot.check_account")
    @patch("pilot.scan",return_value={"group_type":"bracket"})
    @patch("pilot.private",side_effect=TimeoutError)
    def test_no_retry(self,api,*unused):
        with self.assertRaises(TimeoutError):
            p.session(D(10),True,12)
        api.assert_called_once()
        self.assertEqual(api.call_args.args,("AddGroup",))
