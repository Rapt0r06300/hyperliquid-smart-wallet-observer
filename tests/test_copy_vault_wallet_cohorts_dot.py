import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from copy_vault_wallet_cohorts_dot import freeze, signal_arms, SOURCE


class Cohorts(unittest.TestCase):
    def setUp(self):
        self.a, self.b = "0x" + "1"*40, "0x" + "2"*40
        self.name = "LEADERS-OBSERVATION-" + "a"*16 + ".json"
        self.data = {"source": SOURCE, "source_sha256":"a"*64,
                     "schema":"alina.watchlist-leaderboard.v1", "admissible_pnl_oos":False,
                     "observe_utc":"2020-05-01T22:00:00+00:00", "candidats":{self.b:{}},
                     "wallets_observation":[self.a,self.b], "nouveaux_wallets":[self.b],
                     "actuels":1,"nouveaux":1,"univers_observation":2}
    def plan(self):
        return freeze(json.dumps(self.data).encode(), [self.a], self.name)
    def test_both_uses_distinct(self):
        p = self.plan()
        self.assertEqual(p["apprentissage_wallets"], [self.a,self.b])
        self.assertEqual(p["signal_reference_wallets"], [self.a])
        self.assertFalse(p["execution_enabled"])
    def test_no_retroactive_signals(self):
        p = self.plan()
        t = int(datetime(2020,5,2,tzinfo=timezone.utc).timestamp()*1000)
        self.assertEqual(signal_arms(p,self.b,t-1), ())
        self.assertEqual(signal_arms(p,self.b,None), ())
        self.assertEqual(signal_arms(p,self.b,t), ("nouveaux","elargi"))
        self.assertEqual(signal_arms(p,self.a,t), ("reference","elargi"))
    def test_reject_incomplete_cohort(self):
        self.data["wallets_observation"] = [self.b]
        with self.assertRaises(ValueError):
            self.plan()
    def test_refuse_oos_flag(self):
        self.data["admissible_pnl_oos"] = True
        with self.assertRaises(ValueError):
            self.plan()
