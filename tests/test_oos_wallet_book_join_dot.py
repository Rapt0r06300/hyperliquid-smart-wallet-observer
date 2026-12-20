import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from oos_wallet_book_join_dot import coverage
class Coverage(unittest.TestCase):
 def setUp(self):
  self.f=dict(coin="BTC",ts_ms=1000,received_at_ms=1100,post_ack=True,is_snapshot=False,stable_event_id="id",connection_id="sig")
  self.b=dict(coin="BTC",exchange_ts_ms=1000,received_at_ms=1050,connection_id="book",l2_gap_epoch=0,data_origin="REAL_OBSERVED",causal_observation=True,paper_read_only=True,real_execution=False,bid=1,ask=2)
 def test_uses_real_receipt_and_deduplicates(self):
  r=coverage([self.f,self.f],[self.b],1200)
  self.assertEqual((r["matched"],r["fills"],r["exact_duplicates"]),(1,1,1))
 def test_no_future_or_equal_receipt(self):
  r=coverage([self.f],[{**self.b,"received_at_ms":1100},{**self.b,"received_at_ms":1150}],1200)
  self.assertEqual((r["matched"],r["missing_before"]),(0,1))
 def test_stale_not_match_and_not_mislabelled_pnl(self):
  r=coverage([{**self.f,"received_at_ms":35000}],[self.b],35100)
  self.assertEqual(r["stale_before"],1)
  self.assertFalse(r["pnl_proven"])
