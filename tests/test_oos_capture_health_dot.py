import json,tempfile,unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from oos_capture_health_dot import pulse
class CaptureHealth(unittest.TestCase):
 def test_observed_requires_real_receive_time_and_conn(self):
  good=dict(received_at_ms=1000,exchange_ts_ms=990,connection_id="c",l2_gap_epoch=0,data_origin="REAL_OBSERVED",causal_observation=True,paper_read_only=True,real_execution=False,coin="BTC")
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/"t.jsonl"
   rows=[good,{**good,"data_origin":"RECONSTRUCTED"},{**good,"connection_id":""},{**good,"received_at_ms":True},{**good,"exchange_ts_ms":1100}]
   p.write_bytes(b"".join((json.dumps(x)+"\n").encode() for x in rows)+json.dumps(good).encode())
   r=pulse(p,"book",1050)
   self.assertEqual((r["eligible_tail"],r["complete_rows"],r["latest_receive_ms"]),(1,5,1000))
   self.assertFalse(r["daily_coverage_proven"])
 def test_stale_and_missing(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/"t.jsonl"
   self.assertEqual(pulse(p,"fills",500000)["status"],"MISSING")
   p.write_text(json.dumps(dict(received_at_ms=1000,ts_ms=980,connection_id="c",post_ack=True,is_snapshot=False,stable_event_id="id",coin="BTC"))+"\n")
   self.assertEqual(pulse(p,"fills",500000)["status"],"STALE")
