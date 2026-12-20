import subprocess,sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import migrer_ticks_prive_dot as m
class MigrationGuard(unittest.TestCase):
 def test_failed_release_read_never_creates_uploads_or_downloads(self):
  err=subprocess.CalledProcessError(1, ["gh","api"])
  src=dict(state="uploaded",digest="sha256:"+"a"*64,size=8)
  with patch.object(m,"private_only"), patch.object(m,"asset",side_effect=[src,err]), patch.object(m,"gh",side_effect=AssertionError("unexpected mutation")), patch.object(m,"checked_download") as read:
   with self.assertRaises(subprocess.CalledProcessError):
    m.copy("ticks-locaux-test","test-404-no-create.tar")
   read.assert_not_called()

 def test_read_retry_only_for_transient_error(self):
  err=subprocess.CalledProcessError(1, ["gh","api"],stderr="TLS handshake timeout")
  with patch.object(m.subprocess,"check_output",side_effect=[err,"ok"]) as call, patch.object(m.time,"sleep") as pause:
   self.assertEqual(m.gh("api","repos/example"),"ok")
   self.assertEqual(call.call_count,2)
   pause.assert_called_once()

 def test_do_not_retry_writes_or_404(self):
  for args,detail in [(("release","upload"),"TLS handshake timeout"),(("api","-X","POST","repos/example"),"TLS handshake timeout"),(("api","repos/example"),"HTTP 404")]:
   error=subprocess.CalledProcessError(1,["gh"],stderr=detail)
   with self.subTest(args=args), patch.object(m.subprocess,"check_output",side_effect=error) as call, patch.object(m.time,"sleep") as pause:
    with self.assertRaises(subprocess.CalledProcessError):
     m.gh(*args)
    self.assertEqual(call.call_count,1)
    pause.assert_not_called()
