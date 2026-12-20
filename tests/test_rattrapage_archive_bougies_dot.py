import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from rattrapage_archiver_coffre_dot import publish
from rattrapage_bougies_coffre_dot import publish_verified_candles


class CandleArchive(unittest.TestCase):
    def test_exact_candle_lot_reads_back_before_and_after(self):
        state = {"created": False, "draft": True, "reads": []}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            raw = b'{"t":0}\n'
            candle = p / "BTC.jsonl"
            candle.write_bytes(raw)
            archive = p / "bougies.zip"
            proof = {"collecte_terminee": True, "fichiers": {candle.name: hashlib.sha256(raw).hexdigest()}}
            def gh(*args):
                command = args[1]
                if command == "view":
                    if not state["created"]:
                        raise subprocess.CalledProcessError(1, args)
                    return json.dumps({"isDraft": state["draft"], "assets": [{"name": archive.name}],
                                       "url": "https://example.invalid/release"})
                if command == "create":
                    self.assertIn("--draft", args)
                    state["created"] = True
                elif command == "edit":
                    self.assertEqual(state["reads"], [True])
                    state["draft"] = False
                elif command == "download":
                    q = Path(args[args.index("--dir") + 1])
                    (q / archive.name).write_bytes(archive.read_bytes())
                    state["reads"].append(state["draft"])
                else:
                    self.fail(command)
            receipt = publish_verified_candles(p, proof, archive, lambda: None, gh=gh)
            self.assertEqual(state["reads"], [True, False])
            self.assertEqual(receipt["etat"], "PUBLIE_RELU")
            self.assertEqual(receipt["actifs"][archive.name], hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_modified_bytes_rejected_before_github(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "bougies.zip"
            f.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "modifies"):
                publish([f], {"nature":"bougies_1h", "actifs":{f.name:"0"*64}},
                        lambda: self.fail("guard called"),
                        gh=lambda *a: self.fail("GitHub called"), tag_prefix="bougies")
