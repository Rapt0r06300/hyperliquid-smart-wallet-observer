import contextlib
from email.message import Message
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import rattrapage_funding_mois_dot as funding


class FundingCooldown(unittest.TestCase):
    def test_retry_after_seconds_and_http_date(self):
        self.assertEqual(funding.rate_limit_until(None, 1000), 2800)
        self.assertEqual(funding.rate_limit_until("4200", 1000), 5201)
        self.assertEqual(funding.rate_limit_until("Thu, 01 Jan 1970 01:00:00 GMT", 1000), 3601)
        self.assertEqual(funding.rate_limit_until("invalid", 1000), 2800)

    def test_persist_cooldown_without_marking_failed_cell_complete(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "config").mkdir()
            (root / "config/copy_vault_leaders.json").write_text(json.dumps({"vaults":["0x" + "1"*40]}))
            db = sqlite3.connect(root / "CAMPAGNE.sqlite")
            db.execute("CREATE TABLE markets (symbol TEXT)")
            db.execute("INSERT INTO markets VALUES ('BTC')")
            db.commit()
            db.close()
            headers = Message()
            headers["Retry-After"] = "3600"
            error = HTTPError(funding.URL, 429, "", headers, None)
            with patch.object(funding, "fetch", side_effect=error) as request, patch.object(funding.time, "time", return_value=1000), contextlib.redirect_stdout(StringIO()) as output:
                try:
                    funding.run(root, root, max_markets=1, max_wallet_days=1)
                    funding.run(root, root, max_markets=1, max_wallet_days=1)
                    self.assertEqual(request.call_count, 1)
                    results = [json.loads(line) for line in output.getvalue().splitlines()]
                    self.assertEqual([x["arret"] for x in results], ["HTTP_429", "COOLDOWN_429"])
                    self.assertEqual(results[-1]["reprise_apres_unix"], 4601)
                    db = sqlite3.connect(root / "funding-mois/ETAT.sqlite")
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM journal").fetchone()[0], 0)
                    db.close()
                finally:
                    import gc
                    gc.collect()
