from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from reconcilier_migration_privee_dot import PRIVATE, TARGET_TAG, reconcile

class ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.tag = "ticks-locaux-test"
        self.src = "trades.tar"
        self.name = f"{self.tag}--{self.src}"
        self.plan = [dict(tag=self.tag, nom=self.src)]
        self.receipt = dict(tag_source=self.tag, asset_source=self.src, asset=self.name,
                            destination=PRIVATE, release=TARGET_TAG, sha256="a"*64,
                            octets=100, id_prive=7, relu_depuis_prive=True)
        self.asset = dict(name=self.name, size=100, id=7, state="uploaded", digest="sha256:"+"a"*64)

    def test_strict_match_is_not_lab_readiness(self):
        r = reconcile(self.plan, {self.name:self.receipt}, [self.asset])
        self.assertEqual((r["cold_verified"], r["verified_bytes"], r["remaining"]), (1,100,0))
        self.assertFalse(r["lab_readiness_proven"])
        self.assertFalse(r["deletion_authorized"])

    def test_uploaded_not_verified_without_receipt(self):
        r = reconcile(self.plan, {}, [self.asset])
        self.assertEqual(r["awaiting_receipt"], [self.name])
        self.assertEqual(r["cold_verified"], 0)

    def test_drift_never_passes(self):
        for key, wrong in (("id",8), ("size",101), ("digest","sha256:"+"b"*64), ("state","open")):
            with self.subTest(key=key):
                r = reconcile(self.plan, {self.name:self.receipt}, [{**self.asset,key:wrong}])
                self.assertEqual(r["conflicts"], [self.name])

    def test_wrong_destination_and_no_cold_receipt(self):
        for change in (dict(destination="repo-public"), dict(relu_depuis_prive=False)):
            r = reconcile(self.plan, {self.name:{**self.receipt,**change}}, [self.asset])
            self.assertEqual(r["remaining"], 1)
            self.assertEqual(r["conflicts"], [self.name])

    def test_duplicate_inputs(self):
        for plan, assets in ((self.plan*2,[self.asset]), (self.plan,[self.asset]*2)):
            with self.assertRaises(ValueError):
                reconcile(plan, {}, assets)
